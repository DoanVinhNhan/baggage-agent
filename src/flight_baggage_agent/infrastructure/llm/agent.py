"""One Gemini model, one bounded history per turn, native parallel function calls."""

import os

from flight_baggage_agent.application.ports.agent import Call, ImageTurns, ToolChoice
from flight_baggage_agent.application.ports.language_model import InvalidExtraction

from .gemini import GeminiLanguageModel, answer_model_name
from .images import PassengerImages


class GeminiAgentModel(GeminiLanguageModel):
    @classmethod
    def from_env(cls):
        return cls(
            api_key=os.getenv("GEMINI_API_KEY", ""),
            model=os.getenv("GEMINI_AGENT_MODEL") or answer_model_name(),
            model_env="GEMINI_AGENT_MODEL",
        )

    def start(
        self, instructions: str, functions: list[dict], *, history: tuple[tuple[str, str], ...] = (),
        images: ImageTurns = (),
    ):
        return GeminiChat(self, instructions, functions, history, PassengerImages(images))


class GeminiChat:
    def __init__(self, model, instructions, functions, history=(), images=None):
        self.images = images or PassengerImages()
        self.model = model
        self.settings = {}
        self.reset_context(instructions, history)
        self.set_functions(functions)

    def fork(self, instructions, functions, *, history=()):
        return type(self)(self.model, instructions, functions, history, self.images)

    def reset_context(self, instructions: str, history: tuple[tuple[str, str], ...]) -> None:
        self.calls: list[Call] = []
        self.set_instructions(instructions)
        self.history = []
        for index, (question, answer) in enumerate(history):
            self.history.append({"role": "user", "parts": self.images.gemini(question, index)})
            self.history.append({"role": "model", "parts": [{"text": answer}]})

        self.question_index = len(self.history)

    def set_instructions(self, instructions: str) -> None:
        self.settings["systemInstruction"] = {"parts": [{"text": self.images.instructions(instructions)}]}

    def replace_question(self, question: str) -> None:
        self.history[self.question_index] = {"role": "user", "parts": self.images.gemini(question)}

    def map_tool_results(self, project) -> None:
        for i, message in enumerate(self.history):
            if message["role"] != "user":
                continue
            parts = []
            for part in message["parts"]:
                response = part.get("functionResponse")
                if response:
                    part = {**part, "functionResponse": {
                        **response, "response": project(response["response"]),
                    }}
                parts.append(part)
            self.history[i] = {**message, "parts": parts}

    def set_functions(self, functions: list[dict]) -> None:
        self.settings["tools"] = [{"functionDeclarations": functions}]

    def step(
        self, question: str | None, results: list[dict], *, tool_choice: ToolChoice = "required",
        json_output: bool = False,
    ) -> list[Call] | str:
        if question is not None:
            parts = self.images.gemini(question)
        else:
            parts = [
                {
                    "functionResponse": {
                        "name": c.name,
                        "response": result,
                        **({"id": c.id} if c.id else {}),
                    }
                }
                for c, result in zip(self.calls, results, strict=True)
            ]
        self.history.append({"role": "user", "parts": parts})
        payload = {**self.settings, "contents": list(self.history)}
        if json_output:
            payload.pop("tools", None)
            payload["generationConfig"] = {"responseMimeType": "application/json"}
        elif tool_choice == "none" or not payload["tools"][0]["functionDeclarations"]:
            payload.pop("tools", None)
        else:
            mode = "ANY" if tool_choice == "required" else "AUTO"
            payload["toolConfig"] = {"functionCallingConfig": {"mode": mode}}
        candidate = self.model.request(payload)
        # Echo complete model parts including the original thought signatures and IDs.
        try:
            reply = candidate["content"]
            self.history.append(reply)
            self.calls = []
            if tool_choice != "required":
                text = "".join(p.get("text", "") for p in reply["parts"] if not p.get("thought"))
                if text.strip() and (
                    tool_choice == "none" or not any("functionCall" in p for p in reply["parts"])
                ):
                    return text
            for part in reply["parts"]:
                if "functionCall" not in part:
                    continue
                raw = part["functionCall"]
                if not isinstance(raw["name"], str) or not isinstance(raw.get("args", {}), dict):
                    raise TypeError
                self.calls.append(Call(raw["name"], raw.get("args", {}), raw.get("id")))
            if not self.calls:
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            raise InvalidExtraction("Gemini trả sai định dạng gọi công cụ.") from None
        return self.calls
