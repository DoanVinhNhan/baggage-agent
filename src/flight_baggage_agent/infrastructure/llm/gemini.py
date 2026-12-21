"""Gemini generateContent adapter for structured language understanding."""

import os

import httpx

from flight_baggage_agent.application.ports.language_model import ModelError

DEFAULT_MODEL = "gemini-3.6-flash"
MODELS = "https://generativelanguage.googleapis.com/v1beta/models"


class GeminiLanguageModel:
    def __init__(self, *, api_key: str, model: str = DEFAULT_MODEL):
        if not api_key.strip():
            raise ModelError("Thiếu GEMINI_API_KEY.")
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

    def generate(self, *, instructions: str, message: str, schema: dict) -> str:
        payload = {
            "systemInstruction": {"parts": [{"text": instructions}]},
            "contents": [{"role": "user", "parts": [{"text": message}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
            },
        }
        try:
            response = httpx.post(
                f"{MODELS}/{self.model}:generateContent",
                json=payload,
                headers={"x-goog-api-key": self._key},
                timeout=60.0,
                follow_redirects=False,
            )
        except httpx.HTTPError:
            raise ModelError("Không kết nối được tới Gemini.") from None
        if not response.is_success:
            raise ModelError(f"Gemini trả về HTTP {response.status_code}.")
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
