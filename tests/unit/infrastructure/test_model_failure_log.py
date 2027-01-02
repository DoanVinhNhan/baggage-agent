"""Every failed model call leaves its reason in the log, even when the Agent recovers."""

import logging

import httpx
import pytest

from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.infrastructure.llm.gemini import GeminiLanguageModel
from flight_baggage_agent.infrastructure.llm.openrouter import OpenRouterModel

KEY = "sk-secret"
PROMPT = "hộ chiếu B1234567"


def gemini():
    GeminiLanguageModel(api_key=KEY, model="gemini-test").request({"text": PROMPT})


def openrouter():
    OpenRouterModel(api_key=KEY).request(
        [{"role": "user", "content": PROMPT}], [], tool_choice="none")


@pytest.mark.parametrize(("call", "status", "reason"), [
    (gemini, 429, "Gemini trả về HTTP 429 (gemini-test). Đã chạm giới hạn"),
    (openrouter, 402, "OpenRouter trả về lỗi 402. Kiểm tra số dư"),
])
def test_failed_call_logs_the_reason_without_key_or_prompt(monkeypatch, caplog, call, status, reason):
    body = {"error": {"message": f"{KEY} {PROMPT}"}}
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(status, json=body))
    with caplog.at_level(logging.WARNING), pytest.raises(ModelError):
        call()
    record, = caplog.records
    assert reason in record.getMessage()
    assert KEY not in caplog.text and PROMPT not in caplog.text


def test_network_failure_is_logged(monkeypatch, caplog):
    def post(*args, **kwargs):
        raise httpx.ConnectTimeout(KEY)

    monkeypatch.setattr(httpx, "post", post)
    with caplog.at_level(logging.WARNING), pytest.raises(ModelError):
        openrouter()
    assert "Hết thời gian chờ OpenRouter." in caplog.text and KEY not in caplog.text
