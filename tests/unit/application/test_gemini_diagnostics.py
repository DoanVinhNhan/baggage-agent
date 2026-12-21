"""Exercise redacted connectivity diagnostics without calling the provider."""

import runpy
import socket
import ssl
import sys
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.infrastructure.llm.gemini import GeminiLanguageModel

CLI = Path(__file__).resolve().parents[3] / "scripts/dev/inspect_input.py"


@pytest.mark.parametrize(
    ("error", "cause", "expected"),
    [
        (httpx.ReadTimeout, None, "ReadTimeout"),
        (httpx.ConnectTimeout, None, "ConnectTimeout"),
        (httpx.ProxyError, None, "proxy"),
        (httpx.ConnectError, socket.gaierror(8, "secret"), "DNS"),
        (httpx.ConnectError, ssl.SSLCertVerificationError("secret"), "chứng chỉ TLS"),
        (httpx.ConnectError, ssl.SSLError("secret"), "TLS"),
        (httpx.ConnectError, OSError(61, "secret"), "errno 61"),
        (httpx.RemoteProtocolError, None, "RemoteProtocolError"),
    ],
)
def test_generation_network_error(monkeypatch, error, cause, expected):
    exc = error("secret")
    exc.__cause__ = cause
    post = Mock(side_effect=exc)
    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(ModelError, match=expected) as caught:
        GeminiLanguageModel(api_key="secret").generate(instructions="", message="", schema={})
    assert "secret" not in str(caught.value)
    post.assert_called_once()


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (
            httpx.Response(400, json={"error": {"details": [{"reason": "API_KEY_INVALID"}]}}),
            "Khóa API",
        ),
        (httpx.Response(403, text="secret"), "HTTP 403"),
        (httpx.Response(404, text="secret"), "GEMINI_INPUT_MODEL"),
        (httpx.Response(429, text="secret"), "HTTP 429"),
        (httpx.Response(503, text="secret"), "HTTP 503"),
        (httpx.Response(200, json={}), "Không đọc được"),
        (
            httpx.Response(200, json={"supportedGenerationMethods": ["embedContent"]}),
            "không hỗ trợ",
        ),
        (httpx.ConnectTimeout("secret"), "ConnectTimeout"),
    ],
)
def test_check_access_errors(monkeypatch, response, expected):
    monkeypatch.setattr(httpx, "get", Mock(side_effect=[response]))
    with pytest.raises(ModelError, match=expected) as caught:
        GeminiLanguageModel(api_key="secret").check_access()
    assert "secret" not in str(caught.value)


def test_cli_check_never_generates(monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "secret")
    monkeypatch.setenv("GEMINI_INPUT_MODEL", "test-model")
    monkeypatch.setattr(sys, "argv", [str(CLI), "--check"])
    get = Mock(
        return_value=httpx.Response(200, json={"supportedGenerationMethods": ["generateContent"]})
    )
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "post", Mock(side_effect=AssertionError))
    runpy.run_path(str(CLI), run_name="__main__")
    get.assert_called_once()
    assert get.call_args.args[0].endswith("/models/test-model")
    assert get.call_args.kwargs["headers"]["x-goog-api-key"] == "secret"
    assert not get.call_args.kwargs["follow_redirects"]
    out = capsys.readouterr().out
    assert "secret" not in out and "test-model" in out


def test_missing_key_has_separate_error(monkeypatch, capsys):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", [str(CLI), "--check"])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(CLI), run_name="__main__")
    assert exc.value.code == 1
    assert capsys.readouterr().err.strip() == "Thiếu GEMINI_API_KEY."


def test_503_recovers_using_same_model_and_payload(monkeypatch):
    success = httpx.Response(
        200, json={"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{}"}]}}]}
    )
    post = Mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(503, headers={"Retry-After": "5"}),
            success,
        ]
    )
    sleep = Mock()
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr("time.sleep", sleep)
    result = GeminiLanguageModel(api_key="secret").generate(
        instructions="", message="hello", schema={}
    )
    assert result == "{}"
    assert post.call_count == 3
    assert len({call.args[0] for call in post.call_args_list}) == 1
    assert all(call.kwargs["json"] == post.call_args.kwargs["json"] for call in post.call_args_list)
    first, second = [call.args[0] for call in sleep.call_args_list]
    assert 1 <= first <= 1.5 and 5 <= second <= 5.5


@pytest.mark.parametrize(
    ("code", "headers", "count"),
    [
        (503, {}, 3),
        (503, {"Retry-After": "180"}, 1),
        (400, {}, 1),
        (401, {}, 1),
        (403, {}, 1),
        (429, {}, 1),
    ],
)
def test_generation_retries_bounded(monkeypatch, code, headers, count):
    post = Mock(return_value=httpx.Response(code, headers=headers, text="secret"))
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr("time.sleep", Mock())
    with pytest.raises(ModelError, match=f"HTTP {code}") as exc:
        GeminiLanguageModel(api_key="secret").generate(instructions="", message="", schema={})
    assert "secret" not in str(exc.value)
    assert post.call_count == count
