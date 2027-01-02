"""OpenRouter Chat Completions adapter for the single-agent tool loop."""

import json
import math
import os
import re
from collections.abc import Callable
from threading import Lock

import httpx

from flight_baggage_agent.application.ports.agent import Call, ImageTurns, ToolChoice
from flight_baggage_agent.application.ports.language_model import InvalidExtraction, ModelError

from .failure_log import log_model_failure
from .images import PassengerImages

ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "deepseek/deepseek-v4-flash"
DEFAULT_VISION_MODEL = "deepseek/deepseek-v4.1-flash"


def _api_error(code: int) -> ModelError:
    # A provider error body can include the original prompt or credentials.
    hint = {
        400: "Kiểm tra LLM_MODEL và khả năng gọi công cụ.",
        401: "Kiểm tra OPENROUTER_API_KEY.",
        402: "Kiểm tra số dư và hạn mức của khóa OpenRouter.",
        403: "Khóa hoặc tài khoản không được phép gửi yêu cầu này.",
        404: "Kiểm tra LLM_MODEL và nhà cung cấp hỗ trợ gọi công cụ.",
        429: "Đã chạm giới hạn lượt gọi.",
        502: "Nhà cung cấp model trả về lỗi.",
        503: "Không có nhà cung cấp phù hợp đang sẵn sàng.",
    }.get(code, "Không hoàn thành yêu cầu.")
    return ModelError(f"OpenRouter trả về lỗi {code}. {hint}")


class OpenRouterModel:
    def __init__(self, *, api_key: str, model: str = DEFAULT_MODEL, vision_model: str | None = None):
        self._key = api_key.strip()
        if not self._key:
            raise ModelError("Thiếu OPENROUTER_API_KEY.")
        if not re.fullmatch(r"[!-~]+", self._key):
            raise ModelError("OPENROUTER_API_KEY có ký tự không hợp lệ.")
        if not re.fullmatch(r"[\w.-]+/[\w.:-]+", model, re.ASCII):
            raise ModelError("LLM_MODEL cần có dạng nhà-cung-cấp/tên-model của OpenRouter.")
        self.model = model
        self.vision_model = vision_model or (
            DEFAULT_VISION_MODEL if model.partition(":")[0] == DEFAULT_MODEL else model
        )
        if not re.fullmatch(r"[\w.-]+/[\w.:-]+", self.vision_model, re.ASCII):
            raise ModelError("LLM_VISION_MODEL cần có dạng nhà-cung-cấp/tên-model của OpenRouter.")
        self._usage_lock = Lock()
        self.requests_sent = 0
        self.on_response: Callable[[httpx.Response], None] | None = None
        self.total_tokens = 0
        self.turn_cost_usd: float | None = None

    @classmethod
    def from_env(cls) -> "OpenRouterModel":
        return cls(
            api_key=os.getenv("OPENROUTER_API_KEY", ""),
            model=os.getenv("LLM_MODEL") or DEFAULT_MODEL,
            vision_model=os.getenv("LLM_VISION_MODEL"),
        )

    def start(
        self, instructions: str, functions: list[dict], *, history: tuple[tuple[str, str], ...] = (),
        images: ImageTurns = (),
    ) -> "OpenRouterChat":
        self.turn_cost_usd = 0.0
        return OpenRouterChat(self, instructions, functions, history, PassengerImages(images))

    def _record_usage(self, usage: dict) -> None:
        tokens = usage.get("total_tokens")
        if type(tokens) is int and tokens >= 0:
            self.total_tokens += tokens
        cost = usage.get("cost")
        if type(cost) not in (int, float) or not math.isfinite(cost) or cost < 0:
            # A partial total would understate the actual charge for the turn.
            self.turn_cost_usd = None
        elif self.turn_cost_usd is not None:
            self.turn_cost_usd += cost

    @log_model_failure
    def request(
        self, messages: list[dict], tools: list[dict], *, tool_choice: ToolChoice,
        json_output: bool = False,
    ) -> dict:
        has_images = any(m["role"] == "user" and isinstance(m["content"], list) for m in messages)
        model = self.vision_model if has_images else self.model
        payload = {
            "model": model,
            "messages": messages,
            "provider": {"require_parameters": True},
        }
        if json_output:
            payload["response_format"] = {"type": "json_object"}
        elif tools and tool_choice != "none":
            payload.update(tools=tools, tool_choice=tool_choice)
        # Reserve reasoning for Flash research. The final text step and forced
        # tool calls stay non-thinking (DeepSeek V4 rejects forced tools otherwise).
        if model.partition(":")[0] == "deepseek/deepseek-v4-flash" and tool_choice == "auto":
            payload["reasoning"] = {"effort": "high"}
        elif model.startswith("deepseek/deepseek-v4-"):
            payload["reasoning"] = {"enabled": False}
        with self._usage_lock:
            self.requests_sent += 1
        try:
            response = httpx.post(
                ENDPOINT,
                headers={"Authorization": f"Bearer {self._key}"},
                json=payload,
                timeout=httpx.Timeout(200.0 if json_output else 120.0, connect=15.0),
                follow_redirects=False,
            )
        except httpx.TimeoutException:
            raise ModelError("Hết thời gian chờ OpenRouter.") from None
        except httpx.HTTPError:
            raise ModelError("Không kết nối được tới OpenRouter.") from None
        with self._usage_lock:
            if self.on_response is not None:
                self.on_response(response)
        if not response.is_success:
            raise _api_error(response.status_code)
        try:
            body = response.json()
            with self._usage_lock:
                self._record_usage(body.get("usage") or {})
            if "error" in body:
                code = body["error"].get("code")
                if type(code) is int and 400 <= code <= 599:
                    raise _api_error(code)
                raise ModelError("OpenRouter báo lỗi khi tạo phản hồi.")
            choice = body["choices"][0]
            if choice["finish_reason"] not in ("tool_calls", "stop"):
                raise ModelError("OpenRouter không hoàn thành phản hồi.")
            message = choice["message"]
            if message["role"] != "assistant":
                raise ValueError
            return message
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError):
            raise ModelError("Phản hồi OpenRouter không hợp lệ.") from None


def _parse_calls(message: dict) -> list[Call]:
    try:
        raw = message["tool_calls"]
        if not isinstance(raw, list) or not raw:
            raise ValueError
        calls = []
        ids = set()
        for tool in raw:
            call_id = tool["id"]
            name = tool["function"]["name"]
            args = json.loads(tool["function"]["arguments"])
            if (
                tool["type"] != "function"
                or not isinstance(call_id, str)
                or not call_id.strip()
                or call_id in ids
                or not isinstance(name, str)
                or not name.strip()
                or not isinstance(args, dict)
            ):
                raise ValueError
            ids.add(call_id)
            calls.append(Call(name, args, call_id))
        return calls
    except (KeyError, TypeError, ValueError, RecursionError):
        raise InvalidExtraction("OpenRouter trả sai định dạng gọi công cụ.") from None


class OpenRouterChat:
    def __init__(
        self, model: OpenRouterModel, instructions: str, functions: list[dict],
        history=(), images: PassengerImages | None = None,
    ):
        self.images = images or PassengerImages()
        self.model = model
        self.reset_context(instructions, history)
        self.set_functions(functions)

    def fork(self, instructions, functions, *, history=()):
        return type(self)(self.model, instructions, functions, history, self.images)

    def reset_context(self, instructions: str, history: tuple[tuple[str, str], ...]) -> None:
        self.calls: list[Call] = []
        self.history = [self._system_message(instructions)]
        for index, (question, answer) in enumerate(history):
            self.history.append({"role": "user", "content": self.images.openrouter(question, index)})
            self.history.append({"role": "assistant", "content": answer})

        self.question_index = len(self.history)

    def _system_message(self, instructions: str) -> dict:
        return {"role": "system", "content": self.images.instructions(instructions)}

    def set_instructions(self, instructions: str) -> None:
        self.history[0] = self._system_message(instructions)

    def replace_question(self, question: str) -> None:
        self.history[self.question_index] = {"role": "user", "content": self.images.openrouter(question)}

    def map_tool_results(self, project: Callable[[dict], dict]) -> None:
        for i, message in enumerate(self.history):
            if message["role"] == "tool":
                content = project(json.loads(message["content"]))
                self.history[i] = {**message, "content": json.dumps(content, ensure_ascii=False)}

    def set_functions(self, functions: list[dict]) -> None:
        self.tools = [
            {
                "type": "function",
                "function": {
                    "name": f["name"],
                    "description": f["description"],
                    "parameters": f["parametersJsonSchema"],
                },
            }
            for f in functions
        ]

    def step(
        self, question: str | None, results: list[dict], *, tool_choice: ToolChoice = "required",
        json_output: bool = False,
    ) -> list[Call] | str:
        if (question is None) != bool(self.calls) or len(results) != len(self.calls):
            raise ModelError("Kết quả không khớp với lượt gọi công cụ của OpenRouter.")
        if question is not None:
            self.history.append({"role": "user", "content": self.images.openrouter(question)})
        else:
            for call, result in zip(self.calls, results, strict=True):
                self.history.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )
        if json_output:
            reply = self.model.request(list(self.history), [], tool_choice=tool_choice, json_output=True)
        else:
            reply = self.model.request(list(self.history), self.tools, tool_choice=tool_choice)
        text = reply.get("content")
        if tool_choice != "required" and (tool_choice == "none" or not reply.get("tool_calls")):
            if isinstance(text, str) and text.strip():
                # DeepSeek can serialize a tool call as text even with no tools declared.
                prose, marker, _ = text.partition("<｜DSML｜")
                if prose.strip():
                    return prose.rstrip() if marker else prose
                if not reply.get("tool_calls"):
                    raise InvalidExtraction("OpenRouter chỉ trả về cú pháp gọi công cụ.")
            if not reply.get("tool_calls"):
                raise InvalidExtraction("OpenRouter không trả về văn bản trả lời.")
        self.calls = _parse_calls(reply)
        # Preserve opaque provider state for follow-up calls, never expose it to the agent.
        context = "reasoning_details" if reply.get("reasoning_details") else "reasoning"
        fields = ("role", "content", "tool_calls", context)
        self.history.append({field: reply[field] for field in fields if field in reply})
        return self.calls
