"""Gemini generateContent adapter for structured language understanding."""

import os
import socket
import ssl

import httpx

from flight_baggage_agent.application.ports.language_model import ModelError

DEFAULT_MODEL = "gemini-4-hydrogen"
DEFAULT_QUERY_MODEL = "gemini-3.5-flash-lite"
MODELS = "https://generativelanguage.googleapis.com/v1beta/models"
READ_TIMEOUT = 120.0


def input_model_name() -> str:
    """Resolve the model for generation or offline inspection without reading a key."""
    return os.getenv("GEMINI_INPUT_MODEL") or DEFAULT_MODEL


def query_model_name() -> str:
    return os.getenv("GEMINI_QUERY_MODEL") or DEFAULT_QUERY_MODEL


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


def _check_status(response: httpx.Response, model_env: str) -> None:
    if response.is_success:
        return
    hints = {
        400: "Yêu cầu không hợp lệ. Kiểm tra khóa, model và schema.",
        401: "Xác thực thất bại. Kiểm tra GEMINI_API_KEY.",
        403: "Truy cập bị từ chối. Kiểm tra quyền sử dụng Gemini API.",
        404: f"Không tìm thấy tài nguyên. Kiểm tra {model_env}.",
        429: "Đã chạm giới hạn số lần gọi hoặc hạn mức.",
        503: "Dịch vụ tạm thời không sẵn sàng. Ứng dụng đã dừng và không tự gửi lại.",
    }
    hint = hints.get(response.status_code, "")
    # Only match known error codes. Never print provider messages.
    if response.status_code in (400, 401, 403):
        try:
            details = response.json()["error"]["details"]
            if any(d.get("reason") == "API_KEY_INVALID" for d in details):
                hint = "Khóa API không hợp lệ. Kiểm tra GEMINI_API_KEY."
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
    raise ModelError(f"Gemini trả về HTTP {response.status_code}. {hint}".rstrip())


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
        _check_status(response, self._model_env)
        try:
            methods = response.json()["supportedGenerationMethods"]
        except (KeyError, TypeError, ValueError):
            raise ModelError("Không đọc được thông tin model từ Gemini.") from None
        if not isinstance(methods, list) or "generateContent" not in methods:
            raise ModelError("Model đã chọn không hỗ trợ generateContent.")

    def generate(self, *, instructions: str, message: str, schema: dict) -> str:
        payload = generation_payload(instructions=instructions, message=message, schema=schema)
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
        _check_status(response, self._model_env)
        try:
            candidate = response.json()["candidates"][0]
            if candidate["finishReason"] != "STOP":
                raise ModelError("Gemini không hoàn thành phản hồi.")
            parts = candidate["content"]["parts"]
            answer = "".join(part["text"] for part in parts if not part.get("thought"))
            if not answer.strip():
                raise ModelError("Gemini trả về văn bản trống.")
            return answer
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ModelError("Phản hồi Gemini không hợp lệ.") from None
