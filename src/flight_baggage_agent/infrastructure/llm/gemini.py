"""Gemini generateContent adapter for structured language understanding."""

import os
import random
import socket
import ssl
import time

import httpx

from flight_baggage_agent.application.ports.language_model import ModelError

DEFAULT_MODEL = "gemini-3.6-flash"
MODELS = "https://generativelanguage.googleapis.com/v1beta/models"
READ_TIMEOUT = 120.0
MAX_RETRIES = 2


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


def _check_status(response: httpx.Response) -> None:
    if response.is_success:
        return
    hints = {
        400: "Yêu cầu không hợp lệ. Kiểm tra khóa, model và schema.",
        401: "Xác thực thất bại. Kiểm tra GEMINI_API_KEY.",
        403: "Truy cập bị từ chối. Kiểm tra quyền sử dụng Gemini API.",
        404: "Không tìm thấy tài nguyên. Kiểm tra GEMINI_INPUT_MODEL.",
        429: "Đã chạm giới hạn số lần gọi hoặc hạn mức.",
        503: "Dịch vụ tạm thời không sẵn sàng. Thử lại sau hoặc đổi GEMINI_INPUT_MODEL.",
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
    def __init__(self, *, api_key: str, model: str = DEFAULT_MODEL):
        if not api_key.strip():
            raise ModelError("Thiếu GEMINI_API_KEY.")
        if not api_key.strip().isascii() or not api_key.strip().isprintable():
            raise ModelError("GEMINI_API_KEY có ký tự không hợp lệ.")
        if not model or any(not (c.isascii() and (c.isalnum() or c in "-._")) for c in model):
            raise ModelError("Tên model Gemini không hợp lệ.")
        self._key = api_key.strip()
        self.model = model

    @classmethod
    def from_env(cls) -> "GeminiLanguageModel":
        return cls(
            api_key=os.getenv("GEMINI_API_KEY", ""),
            model=os.getenv("GEMINI_INPUT_MODEL") or DEFAULT_MODEL,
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
        _check_status(response)
        try:
            methods = response.json()["supportedGenerationMethods"]
        except (KeyError, TypeError, ValueError):
            raise ModelError("Không đọc được thông tin model từ Gemini.") from None
        if not isinstance(methods, list) or "generateContent" not in methods:
            raise ModelError("Model đã chọn không hỗ trợ generateContent.")

    def generate(self, *, instructions: str, message: str, schema: dict) -> str:
        payload = {
            "systemInstruction": {"parts": [{"text": instructions}]},
            "contents": [{"role": "user", "parts": [{"text": message}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
            },
        }
        for attempt in range(MAX_RETRIES + 1):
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
            # Do not repeat a POST after an ambiguous timeout or a client error.
            if response.status_code != 503 or attempt == MAX_RETRIES:
                break
            retry_after = response.headers.get("Retry-After", "").strip()
            if retry_after and (not retry_after.isdecimal() or len(retry_after) > 2):
                break
            delay = max(2**attempt, int(retry_after or 0))
            if delay > 30:
                break
            time.sleep(delay + random.uniform(0, 0.5))
        _check_status(response)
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
