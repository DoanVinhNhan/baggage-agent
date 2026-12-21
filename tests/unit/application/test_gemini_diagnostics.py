"""Exercise redacted connectivity diagnostics without calling the provider."""

import json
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


@pytest.mark.parametrize(
    ("code", "headers"),
    [
        (503, {}),
        (503, {"Retry-After": "5"}),
        (503, {"Retry-After": "180"}),
        (400, {}),
        (401, {}),
        (403, {}),
        (429, {}),
    ],
)
def test_generation_never_retries(monkeypatch, code, headers):
    post = Mock(return_value=httpx.Response(code, headers=headers, text="secret"))
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr("time.sleep", Mock(side_effect=AssertionError))
    with pytest.raises(ModelError, match=f"HTTP {code}") as exc:
        GeminiLanguageModel(api_key="secret").generate(instructions="", message="", schema={})
    assert "secret" not in str(exc.value)
    post.assert_called_once()


QUESTION = "Sữa rửa mặt có được phép đưa lên máy bay không?"


@pytest.mark.parametrize(
    ("configured", "expected"),
    [(None, "gemini-4-hydrogen"), ("", "gemini-4-hydrogen"), ("test-model", "test-model")],
)
def test_cli_preview_is_offline_without_key(monkeypatch, capsys, configured, expected):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    if configured is None:
        monkeypatch.delenv("GEMINI_INPUT_MODEL", raising=False)
    else:
        monkeypatch.setenv("GEMINI_INPUT_MODEL", configured)
    monkeypatch.setattr(httpx, "get", Mock(side_effect=AssertionError))
    monkeypatch.setattr(httpx, "post", Mock(side_effect=AssertionError))
    monkeypatch.setattr(sys, "argv", [str(CLI), "--dry-run", QUESTION])
    runpy.run_path(str(CLI), run_name="__main__")
    out = capsys.readouterr().out
    assert "Chưa gửi" in out and QUESTION in out and "Số tệp đính kèm: 0" in out
    assert f"Model dự kiến: {expected}." in out


def test_cli_preview_matches_single_post_and_excludes_key(monkeypatch, capsys):
    monkeypatch.delenv("GEMINI_INPUT_MODEL", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "example-secret-key")
    monkeypatch.setattr(httpx, "get", Mock(side_effect=AssertionError))
    post = Mock(return_value=httpx.Response(503, headers={"Retry-After": "2"}))
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(sys, "argv", [str(CLI), "--dry-run", "--raw", QUESTION])
    runpy.run_path(str(CLI), run_name="__main__")
    post.assert_not_called()
    out = capsys.readouterr().out
    assert "example-secret-key" not in out
    body = json.loads(out)
    assert set(body) == {"systemInstruction", "contents", "generationConfig"}
    assert body["generationConfig"]["responseJsonSchema"]
    for msg in [body["systemInstruction"], *body["contents"]]:
        assert all(set(part) == {"text"} for part in msg["parts"])
    assert json.loads(body["contents"][0]["parts"][0]["text"])["raw_text"] == QUESTION

    monkeypatch.setattr(sys, "argv", [str(CLI), QUESTION])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(CLI), run_name="__main__")
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert not captured.out and "HTTP 503" in captured.err and "không tự gửi lại" in captured.err
    post.assert_called_once()
    assert post.call_args.args[0].endswith("/models/gemini-4-hydrogen:generateContent")
    assert post.call_args.kwargs["json"] == body


def test_cli_dry_run_cannot_trigger_online_check(monkeypatch):
    monkeypatch.setattr(httpx, "get", Mock(side_effect=AssertionError))
    monkeypatch.setattr(httpx, "post", Mock(side_effect=AssertionError))
    monkeypatch.setattr(sys, "argv", [str(CLI), "--dry-run", "--check"])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(CLI), run_name="__main__")
    assert exc.value.code == 2


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            {
                "status": "FAILED_PRECONDITION",
                "message": "User location is not supported for the API use. secret",
            },
            "vị trí",
        ),
        (
            {
                "status": "INVALID_ARGUMENT",
                "message": "secret",
                "details": [
                    {
                        "fieldViolations": [
                            {
                                "field": "generation_config.response_json_schema",
                                "description": "Bad value secret",
                            }
                        ]
                    }
                ],
            },
            "responseJsonSchema",
        ),
        ({"status": "INVALID_ARGUMENT", "message": "API key not valid. secret"}, "GEMINI_API_KEY"),
        ({"message": "Model is not supported. secret"}, "GEMINI_QUERY_MODEL"),
        ({"message": "Free tier billing secret"}, "thanh toán"),
        ({"status": "FAILED_PRECONDITION", "message": "secret"}, "FAILED_PRECONDITION"),
        (
            {
                "status": "secret",
                "message": ["secret"],
                "details": [None, {"fieldViolations": None}],
            },
            "Chưa xác định",
        ),
        (None, "Chưa xác định"),
    ],
)
def test_safe_400_reasons_for_query_model(monkeypatch, error, expected):
    monkeypatch.setenv("GEMINI_API_KEY", "secret")
    monkeypatch.setenv("GEMINI_QUERY_MODEL", "writer-2")
    post = Mock(return_value=httpx.Response(400, json={"error": error}))
    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(ModelError) as caught:
        GeminiLanguageModel.for_queries().generate(instructions="", message="secret", schema={})
    diagnostic = str(caught.value)
    assert "HTTP 400" in diagnostic and "writer-2" in diagnostic
    assert expected in diagnostic and "secret" not in diagnostic
    post.assert_called_once()
