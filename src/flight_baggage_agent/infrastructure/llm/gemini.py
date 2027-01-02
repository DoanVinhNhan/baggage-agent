"""Gemini generateContent adapter for structured language understanding."""

import os
import socket
import ssl
from collections.abc import Callable
from threading import Lock

import httpx

from flight_baggage_agent.application.ports.language_model import ModelError

from .failure_log import log_model_failure

DEFAULT_MODEL = "gemini-4-hydrogen"
DEFAULT_QUERY_MODEL = "gemini-3.5-flash-lite"
DEFAULT_ANSWER_MODEL = "gemini-3.8-flash"
MODELS = "https://generativelanguage.googleapis.com/v1beta/models"
READ_TIMEOUT = 120.0


def input_model_name() -> str:
    """Resolve the model for generation or offline inspection without reading a key."""
    return os.getenv("GEMINI_INPUT_MODEL") or DEFAULT_MODEL


def query_model_name() -> str:
    return os.getenv("GEMINI_QUERY_MODEL") or DEFAULT_QUERY_MODEL


def answer_model_name() -> str:
    return os.getenv("GEMINI_ANSWER_MODEL") or DEFAULT_ANSWER_MODEL


def generation_payload(*, instructions: str, message: str, schema: dict) -> dict:
    """Build the text-only request body used for both preview and generation."""
    return {
        "systemInstruction": {"parts": [{"text": instructions}]},
        "contents": [{"role": "user", "parts": [{"text": message}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": schema,
        },
    }


def _network_error(error: httpx.HTTPError) -> str:
    # Raw exceptions may include credentials, headers or request content.
    code = type(error).__name__
    if isinstance(error, httpx.ReadTimeout):
        return f"{code} — Gemini chưa gửi dữ liệu trong {READ_TIMEOUT:g} giây."
    if isinstance(error, httpx.ConnectTimeout):
        return f"{code} — Hết thời gian mở kết nối tới Gemini."
    if isinstance(error, httpx.ProxyError):
        return f"{code} — Không kết nối được qua proxy."
    cause: BaseException | None = error
    for _ in range(6):
        if cause is None:
            break
        if isinstance(cause, socket.gaierror):
            return f"{code} — DNS không phân giải được tên máy chủ."
        if isinstance(cause, ssl.SSLCertVerificationError):
            return f"{code} — Không xác minh được chứng chỉ TLS của kết nối."
        if isinstance(cause, ssl.SSLError):
            return f"{code} — Lỗi thiết lập kết nối TLS."
        if isinstance(cause, OSError) and cause.errno is not None:
            return f"{code} — Lỗi mạng hệ điều hành (errno {cause.errno})."
        cause = cause.__cause__ or cause.__context__
    return f"{code} — Không nhận được phản hồi HTTP từ Gemini."


def _client_error_hint(response: httpx.Response, model_env: str, fallback: str) -> str:
    """Match provider diagnostics without echoing free text, keys or request data."""
    try:
        body = response.json()
    except ValueError:
        return fallback
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return fallback
    details = error.get("details")
    notes = [error.get("message")]
    for detail in details if isinstance(details, list) else ():
        if not isinstance(detail, dict):
            continue
        if detail.get("reason") == "API_KEY_INVALID":
            return "Khóa API không hợp lệ. Kiểm tra GEMINI_API_KEY."
        violations = detail.get("fieldViolations")
        for issue in violations if isinstance(violations, list) else ():
            if isinstance(issue, dict):
                notes.extend((issue.get("field"), issue.get("description")))
    if response.status_code != 400:
        return fallback
    status = error.get("status")
    prefix = f"{status}. " if status in ("INVALID_ARGUMENT", "FAILED_PRECONDITION") else ""
    text = " ".join(n for n in notes if isinstance(n, str)).lower().replace("_", "")
    if "api key not valid" in text:
        reason = "Khóa API không hợp lệ. Kiểm tra GEMINI_API_KEY."
    elif "location is not supported" in text:
        reason = "Gemini chưa hỗ trợ vị trí gửi yêu cầu."
    elif any(
        term in text
        for term in ("too many states", "too many branching", "too complex", "schema complexity")
    ):
        reason = "Schema đầu ra quá phức tạp đối với model."
    elif "schema" in text:
        reason = "Gemini từ chối schema đầu ra (generationConfig.responseJsonSchema)."
    elif "billing" in text or "free tier" in text:
        reason = "Kiểm tra điều kiện sử dụng và thanh toán của dự án cho model này."
    elif "model" in text and ("not supported" in text or "not available" in text):
        reason = f"Model không hỗ trợ yêu cầu này. Kiểm tra {model_env}."
    elif "generationconfig" in text:
        reason = "Gemini từ chối cấu hình tạo nội dung (generationConfig)."
    elif status == "FAILED_PRECONDITION":
        reason = "Chưa đáp ứng điều kiện sử dụng của Gemini."
    else:
        reason = fallback
    return prefix + reason


def _check_status(response: httpx.Response, model_env: str, model: str) -> None:
    if response.is_success:
        return
    hints = {
        400: "Gemini từ chối yêu cầu. Chưa xác định được nguyên nhân cụ thể.",
        401: "Xác thực thất bại. Kiểm tra GEMINI_API_KEY.",
        403: "Truy cập bị từ chối. Kiểm tra quyền sử dụng Gemini API.",
        404: f"Không tìm thấy tài nguyên. Kiểm tra {model_env}.",
        429: "Đã chạm giới hạn số lần gọi hoặc hạn mức.",
        503: "Dịch vụ tạm thời không sẵn sàng. Ứng dụng đã dừng và không tự gửi lại.",
    }
    hint = hints.get(response.status_code, "")
    if response.status_code in (400, 401, 403):
        hint = _client_error_hint(response, model_env, hint)
    raise ModelError(f"Gemini trả về HTTP {response.status_code} ({model}). {hint}".rstrip())


class GeminiLanguageModel:
    def __init__(
        self, *, api_key: str, model: str = DEFAULT_MODEL, model_env: str = "GEMINI_INPUT_MODEL"
    ):
        if not api_key.strip():
            raise ModelError("Thiếu GEMINI_API_KEY.")
        if not api_key.strip().isascii() or not api_key.strip().isprintable():
            raise ModelError("GEMINI_API_KEY có ký tự không hợp lệ.")
        if not model or any(not (c.isascii() and (c.isalnum() or c in "-._")) for c in model):
            raise ModelError("Tên model Gemini không hợp lệ.")
        self._usage_lock = Lock()
        self.requests_sent = 0
        self.on_response: Callable[[httpx.Response], None] | None = None
        self.total_tokens = 0
        self._key = api_key.strip()
        self.model = model
        self._model_env = model_env

    @classmethod
    def from_env(cls) -> "GeminiLanguageModel":
        return cls(
            api_key=os.getenv("GEMINI_API_KEY", ""),
            model=input_model_name(),
        )

    @classmethod
    def for_queries(cls) -> "GeminiLanguageModel":
        return cls(
            api_key=os.getenv("GEMINI_API_KEY", ""),
            model=query_model_name(),
            model_env="GEMINI_QUERY_MODEL",
        )

    @classmethod
    def for_answers(cls) -> "GeminiLanguageModel":
        return cls(
            api_key=os.getenv("GEMINI_API_KEY", ""),
            model=answer_model_name(),
            model_env="GEMINI_ANSWER_MODEL",
        )

    def check_access(self) -> None:
        """Read model metadata without sending a prompt or generating content."""
        try:
            response = httpx.get(
                f"{MODELS}/{self.model}",
                headers={"x-goog-api-key": self._key},
                timeout=15.0,
                follow_redirects=False,
            )
        except httpx.HTTPError as exc:
            raise ModelError(_network_error(exc)) from None
        _check_status(response, self._model_env, self.model)
        try:
            methods = response.json()["supportedGenerationMethods"]
        except (KeyError, TypeError, ValueError):
            raise ModelError("Không đọc được thông tin model từ Gemini.") from None
        if not isinstance(methods, list) or "generateContent" not in methods:
            raise ModelError("Model đã chọn không hỗ trợ generateContent.")

    @log_model_failure
    def request(self, payload: dict) -> dict:
        with self._usage_lock:
            self.requests_sent += 1
        try:
            response = httpx.post(
                f"{MODELS}/{self.model}:generateContent",
                json=payload,
                headers={"x-goog-api-key": self._key},
                timeout=httpx.Timeout(READ_TIMEOUT, connect=15.0),
                follow_redirects=False,
            )
        except httpx.HTTPError as exc:
            raise ModelError(_network_error(exc)) from None
        with self._usage_lock:
            if self.on_response is not None:
                self.on_response(response)
        _check_status(response, self._model_env, self.model)
        try:
            body = response.json()
            candidate = body["candidates"][0]
            tokens = (body.get("usageMetadata") or {}).get("totalTokenCount")
            if isinstance(tokens, int):
                with self._usage_lock:
                    self.total_tokens += tokens
            if candidate["finishReason"] != "STOP":
                raise ModelError("Gemini không hoàn thành phản hồi.")
            return candidate
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ModelError("Phản hồi Gemini không hợp lệ.") from None

    def generate(self, *, instructions: str, message: str, schema: dict) -> str:
        payload = generation_payload(instructions=instructions, message=message, schema=schema)
        candidate = self.request(payload)
        try:
            parts = candidate["content"]["parts"]
            answer = "".join(part["text"] for part in parts if not part.get("thought"))
            if not answer.strip():
                raise ModelError("Gemini trả về văn bản trống.")
            return answer
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ModelError("Phản hồi Gemini không hợp lệ.") from None
