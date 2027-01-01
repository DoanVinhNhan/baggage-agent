"""OpenRouter protocol and error handling. No network access or real credentials."""

import json
from unittest.mock import Mock

import httpx
import pytest

from flight_baggage_agent.application.ports.agent import Call
from flight_baggage_agent.application.ports.language_model import InvalidExtraction, ModelError
from flight_baggage_agent.application.queries.agent_tools import declaration
from flight_baggage_agent.infrastructure.llm.openrouter import DEFAULT_MODEL, OpenRouterModel
from flight_baggage_agent.interfaces.cli.agent import build_agent_model


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-test-key")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setattr(httpx.Client, "send", Mock(side_effect=AssertionError("network")))


def call(id="abc", name="get_baggage", arguments="{}"):
    return {"type": "function", "id": id, "function": {"name": name, "arguments": arguments}}


def reply(*calls, reason="tool_calls", cost=0.002):
    message = {
        "role": "assistant",
        "content": None,
        "tool_calls": calls,
        "reasoning_details": [{"type": "reasoning.encrypted", "data": "opaque-test-data"}],
    }
    return httpx.Response(
        200,
        json={
            "choices": [{"finish_reason": reason, "message": message}],
            "usage": {"total_tokens": 41, "cost": cost},
        },
    )


def test_replace_question_refreshes_only_current_evidence_for_both_providers(monkeypatch):
    from flight_baggage_agent.infrastructure.llm.agent import GeminiChat

    history = (("Câu cũ", "Phản hồi cũ"),)
    stub = Mock(side_effect=[reply(call()), reply(call())])
    monkeypatch.setattr(httpx, "post", stub)
    chat = build_agent_model().start("Hướng dẫn", [declaration("get_baggage")], history=history)
    chat.step("Đoạn cũ", [])
    chat.replace_question("Đoạn còn lại")
    chat.step(None, [{"pieces": []}])
    first, second = [c.kwargs["json"]["messages"] for c in stub.call_args_list]
    assert first[3]["content"] == "Đoạn cũ"
    assert first[:3] == second[:3] and second[3]["content"] == "Đoạn còn lại"
    assert second[-1]["tool_call_id"] == "abc"

    provider = Mock()
    reply_part = {"functionCall": {"name": "get_baggage", "args": {}, "id": "abc"}}
    provider.request.return_value = {"content": {"role": "model", "parts": [reply_part]}}
    gemini = GeminiChat(provider, "Hướng dẫn", [], history)
    gemini.step("Đoạn cũ", [])
    gemini.replace_question("Đoạn còn lại")
    gemini.step(None, [{"pieces": []}])
    first, second = [c.args[0]["contents"] for c in provider.request.call_args_list]
    assert first[:2] == second[:2] and first[2]["parts"][0]["text"] == "Đoạn cũ"
    assert second[2]["parts"][0]["text"] == "Đoạn còn lại"
    assert second[3]["parts"] == [reply_part]
    assert second[-1]["parts"][0]["functionResponse"]["id"] == "abc"


@pytest.mark.parametrize("provider", ["openrouter", "gemini"])
def test_expired_reader_links_disappear_from_replayed_tool_results(monkeypatch, provider):
    from flight_baggage_agent.infrastructure.llm.agent import GeminiChat

    functions = [declaration("read")]
    if provider == "openrouter":
        stub = Mock(side_effect=[reply(call("first")), reply(call("second")), reply(call("third"))])
        monkeypatch.setattr(httpx, "post", stub)
        chat = build_agent_model().start("Đọc", functions)
    else:
        gemini = Mock()
        stub = gemini.request
        stub.side_effect = [{"content": {"role": "model", "parts": [
            {"functionCall": {"name": "read", "args": {}, "id": key}}
        ]}} for key in ("first", "second", "third")]
        chat = GeminiChat(gemini, "Đọc", functions)
    chat.step("Tìm", [])
    chat.step(None, [{"matches": [{"ref": "C1", "text": "Gốc", "section_ref": "H1",
                                  "pages_ref": {"page_start": 2, "page_end": 2}}]}])

    def project(data):
        return {"matches": [{k: v for k, v in row.items() if k != "section_ref"}
                            for row in data["matches"]]}

    chat.map_tool_results(project)
    chat.step(None, [{"passages": [{"ref": "C2", "text": "Tiếp"}]}])
    before, after = stub.call_args_list[1:]
    if provider == "openrouter":
        old, new = [req.kwargs["json"]["messages"][3] for req in (before, after)]
        assert old["tool_call_id"] == new["tool_call_id"] == "first"
        old, new = json.loads(old["content"]), json.loads(new["content"])
    else:
        old, new = [req.args[0]["contents"][2]["parts"][0]["functionResponse"]
                    for req in (before, after)]
        assert old["id"] == new["id"] == "first"
        old, new = old["response"], new["response"]
    assert old["matches"][0]["section_ref"] == "H1"
    assert new == {"matches": [{"ref": "C1", "text": "Gốc",
                                "pages_ref": {"page_start": 2, "page_end": 2}}]}


def test_parallel_tool_results_and_turn_isolation(monkeypatch):
    first = reply(call("a"), call("b", "get_flight_context"))
    end = call("c", "finish", '{"kind":"clarify","answer":"Hãng nào?"}')
    stub = Mock(side_effect=[first, reply(end), reply(end, cost=0)])
    monkeypatch.setattr(httpx, "post", stub)
    functions = [declaration(n) for n in ("get_baggage", "get_flight_context", "finish")]
    model = build_agent_model()
    assert isinstance(model, OpenRouterModel) and model.model == DEFAULT_MODEL
    chat = model.start("instructions", functions)
    assert chat.step("my question", []) == [
        Call("get_baggage", {}, "a"),
        Call("get_flight_context", {}, "b"),
    ]
    results = [{"pieces": ["Ba lô"]}, {"segments": []}]
    assert chat.step(None, results) == [
        Call("finish", {"kind": "clarify", "answer": "Hãng nào?"}, "c")
    ]
    initial, second = stub.call_args_list
    assert initial.args == ("https://openrouter.ai/api/v1/chat/completions",)
    assert initial.kwargs["headers"]["Authorization"] == "Bearer fake-test-key"
    assert initial.kwargs["follow_redirects"] is False
    body = initial.kwargs["json"]
    assert body["model"] == DEFAULT_MODEL and "fake-test-key" not in str(body)
    assert body["reasoning"] == {"enabled": False}
    assert body["tool_choice"] == "required" and body["provider"]["require_parameters"]
    assert body["tools"][-1]["function"]["parameters"] == functions[-1]["parametersJsonSchema"]
    assert "parametersJsonSchema" not in str(body)
    assert body["messages"] == [
        {"role": "system", "content": "instructions"},
        {"role": "user", "content": "my question"},
    ]
    followup = second.kwargs["json"]["messages"]
    assert followup[2] == first.json()["choices"][0]["message"]
    assert [r["tool_call_id"] for r in followup[3:] if r["role"] == "tool"] == ["a", "b"]
    assert [json.loads(r["content"]) for r in followup[3:]] == results
    assert model.turn_cost_usd == pytest.approx(0.004)
    assert model.requests_sent == 2 and model.total_tokens == 82

    model.start("new", functions).step("new question", [])
    assert len(stub.call_args.kwargs["json"]["messages"]) == 2
    assert model.turn_cost_usd == 0 and model.total_tokens == 123


@pytest.mark.parametrize("content", [None, "", "  ", "\n<｜DSML｜tool_calls>read"])
def test_final_step_rejects_missing_prose_without_retry(monkeypatch, content):
    response = reply(reason="stop").json()
    response["choices"][0]["message"]["content"] = content
    stub = Mock(return_value=httpx.Response(200, json=response))
    monkeypatch.setattr(httpx, "post", stub)
    chat = build_agent_model().start("Hướng dẫn", [declaration("read")])
    with pytest.raises(InvalidExtraction, match="văn bản|cú pháp"):
        chat.step("Thử", [], tool_choice="none")
    stub.assert_called_once()
    assert {"tools", "tool_choice"}.isdisjoint(stub.call_args.kwargs["json"])
    assert stub.call_args.kwargs["json"]["reasoning"] == {"enabled": False}


def test_final_step_keeps_only_prose_before_inline_call(monkeypatch):
    response = reply(reason="stop").json()
    response["choices"][0]["message"]["content"] = "Đã xem [D1, tr. 2]. \n<｜DSML｜tool_calls>R32"
    monkeypatch.setattr(httpx, "post", Mock(return_value=httpx.Response(200, json=response)))
    chat = build_agent_model().start("Hướng dẫn", [])
    assert chat.step("Thử", [], tool_choice="none") == "Đã xem [D1, tr. 2]."


def test_missing_cost_is_not_reported_as_free(monkeypatch):
    stub = Mock(side_effect=[reply(call(), cost=None), reply(call("new"))])
    monkeypatch.setattr(httpx, "post", stub)
    model = OpenRouterModel.from_env()
    chat = model.start("test", [])
    chat.step("first", [])
    with pytest.raises(ModelError, match="không khớp"):
        chat.step(None, [])
    stub.assert_called_once()
    chat.step(None, [{"pieces": []}])
    assert model.turn_cost_usd is None


@pytest.mark.parametrize("code", [302, 400, 401, 402, 403, 404, 429, 502, 503])
def test_errors_are_sanitized_and_not_retried(monkeypatch, code):
    error = {"error": {"message": "fake-test-key", "code": code}}
    post = Mock(return_value=httpx.Response(code, json=error))
    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(ModelError, match=str(code)) as exc:
        OpenRouterModel.from_env().start("test", []).step("secret-question", [])
    assert "fake-test-key" not in str(exc.value)
    post.assert_called_once()


@pytest.mark.parametrize(
    "response",
    [
        httpx.ConnectError("fake-test-key"),
        httpx.ReadTimeout("fake-test-key"),
        httpx.Response(200, json={"error": {"code": 429, "message": "fake-test-key"}}),
        httpx.Response(200, text="fake-test-key"),
        httpx.Response(200, json={"choices": []}),
        reply(),
        reply(call(), reason="length"),
        reply(call(), call()),
        reply(call(None)),
        reply(call(name="")),
        reply(call(arguments="fake-test-key")),
        reply(call(arguments="[]")),
    ],
)
def test_no_unvalidated_answers_or_raw_errors(monkeypatch, response):
    post = Mock(side_effect=[response])
    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(ModelError, match="OpenRouter") as exc:
        OpenRouterModel.from_env().start("test", []).step("test", [])
    assert "fake-test-key" not in str(exc.value)
    post.assert_called_once()


@pytest.mark.parametrize(
    "env, value, error",
    [
        ("OPENROUTER_API_KEY", "", "OPENROUTER_API_KEY"),
        ("OPENROUTER_API_KEY", "test\nkey", "OPENROUTER_API_KEY"),
        ("LLM_MODEL", "invalid model", "LLM_MODEL"),
        ("LLM_PROVIDER", "openruter", "LLM_PROVIDER"),
    ],
)
def test_bad_config_fails_locally(monkeypatch, env, value, error):
    monkeypatch.setenv(env, value)
    monkeypatch.setenv("GEMINI_API_KEY", "unused")
    with pytest.raises((ValueError, ModelError), match=error):
        build_agent_model()


def test_followup_has_native_roles(monkeypatch):
    stub = Mock(return_value=reply(call()))
    monkeypatch.setattr(httpx, "post", stub)
    model = build_agent_model()
    history = (("Mang đồ ăn lên máy bay được không?", "Bạn bay hãng nào?"),)
    model.start("Hướng dẫn", [], history=history).step("Vietjet, mình mang bánh mì.", [])
    assert stub.call_args.kwargs["json"]["messages"] == [
        {"role": "system", "content": "Hướng dẫn"},
        {"role": "user", "content": history[0][0]},
        {"role": "assistant", "content": history[0][1]},
        {"role": "user", "content": "Vietjet, mình mang bánh mì."},
    ]
