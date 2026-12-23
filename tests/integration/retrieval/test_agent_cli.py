"""Run the shipped command and data. Replace only model and web HTTP calls."""

import json
import runpy
import sys
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from flight_baggage_agent.infrastructure.llm.official_search import OfficialSearch

ROOT = Path(__file__).resolve().parents[3]
CLI = ROOT / "scripts/dev/inspect_retrieval.py"
QUESTION = "Tôi xách theo đồ ăn để ăn trong chuyến bay được không?"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for key in ("LLM_PROVIDER", "LLM_MODEL", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "offline-credential")
    monkeypatch.setenv("GEMINI_AGENT_MODEL", "my-agent")
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    monkeypatch.setattr(httpx.Client, "send", Mock(side_effect=AssertionError("network")))


def run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", [str(CLI), *args])
    runpy.run_path(str(CLI), run_name="__main__")


def response(*pairs):
    parts = [
        {"functionCall": {"name": name, "args": args, "id": str(i)}}
        for i, (name, args) in enumerate(pairs)
    ]
    parts[0]["thoughtSignature"] = "signature-private"
    return httpx.Response(
        200,
        json={
            "candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}],
            "usageMetadata": {"totalTokenCount": 37},
        },
    )


@pytest.mark.parametrize("backend", ["bm25", "gemini"])
def test_single_model_keeps_question_sources_and_signatures(monkeypatch, capsys, backend):
    requests = []

    def post(url, **kwargs):
        if url.endswith(":embedContent"):
            assert backend == "gemini"
            return httpx.Response(200, json={"embedding": {"values": [1.0] * 768}})
        assert url.endswith("/my-agent:generateContent")
        body = kwargs["json"]
        requests.append(body)
        assert QUESTION in body["contents"][0]["parts"][0]["text"]
        assert "responseJsonSchema" not in str(body)
        assert body["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"
        assert "search_web" not in [f["name"] for f in body["tools"][0]["functionDeclarations"]]
        if len(requests) == 1:
            return response(
                (
                    "search_knowledge",
                    {
                        "query": "Food brought by passengers for on-board consumption",
                        "baggage_type": "cabin",
                        "scope": "airline",
                    },
                ),
                (
                    "search_knowledge",
                    {"query": "Thực phẩm trong hành lý xách tay", "baggage_type": "cabin"},
                ),
            )
        history = body["contents"]
        assert history[1]["parts"][0]["thoughtSignature"] == "signature-private"
        results = [r["functionResponse"] for r in history[2]["parts"]]
        assert [r["id"] for r in results] == ["0", "1"]
        assert all(r["response"]["matches"] for r in results)
        assert "text" in results[0]["response"]["matches"][0]
        return response(
            ("finish", {"kind": "policy", "answer": "Nội dung tổng hợp cho hành khách [S1]."})
        )

    monkeypatch.setattr(httpx, "post", post)
    run(
        monkeypatch,
        "--answer",
        "--strict",
        "--backend",
        backend,
        "--text",
        QUESTION,
        "--top-k",
        "3",
        "--trace",
    )
    captured = capsys.readouterr()
    assert len(requests) == 2
    assert len(requests[0]["contents"]) == 1
    assert "Nội dung tổng hợp" in captured.out and "Nguồn đối chiếu" in captured.out
    assert "signature-private" not in captured.err and "offline-credential" not in captured.err
    events = [json.loads(line) for line in captured.err.splitlines() if line.startswith("{")]
    assert events[-1]["generation_requests"] == 2 and events[-1]["tokens"] == 74
    assert events[-1]["embedding_requests"] == (2 if backend == "gemini" else 0)
    assert len(events[-1]["searches"]) == 2


def test_read_document_real_adjacent_chunks(monkeypatch, capsys):
    def post(url, **kwargs):
        h = kwargs["json"]["contents"]
        if len(h) == 1:
            return response(
                (
                    "search_knowledge",
                    {
                        "query": "Food brought by passengers for on-board consumption",
                        "baggage_type": "cabin",
                        "scope": "airline",
                        "carrier": "VJ",
                    },
                )
            )
        last = h[-1]["parts"][0]["functionResponse"]["response"]
        if len(h) == 3:
            assert "VJ" in last["matches"][0]["carriers"]
            return response(("read_document", {"ref": "S1"}))
        assert last["neighbours"] and all("VJ" in row["carriers"] for row in last["neighbours"])
        return response(("finish", {"kind": "policy", "answer": "Đọc thêm [S2]."}))

    monkeypatch.setattr(httpx, "post", post)
    run(monkeypatch, "--answer", "--backend", "bm25", "--text", QUESTION, "--top-k", "1")
    captured = capsys.readouterr()
    assert "Đọc thêm [S2]" in captured.out and "vietjetair.com" in captured.out
    assert "query" not in captured.err


def test_chat_is_session_scoped(monkeypatch, capsys):
    messages = iter(["Câu thứ hai", "/reset", "Câu thứ ba", "/exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(messages))
    snapshots = []

    def post(url, **kwargs):
        snapshots.append(json.loads(kwargs["json"]["contents"][0]["parts"][0]["text"]))
        return response(("finish", {"kind": "clarify", "answer": "Bạn đi hãng nào?"}))

    monkeypatch.setattr(httpx, "post", post)
    run(monkeypatch, "--chat", "--backend", "bm25", "--text", "Câu đầu tiên")
    assert "Đã bắt đầu phiên mới" in capsys.readouterr().out
    assert snapshots[1]["history"] == [["Câu đầu tiên", "Bạn đi hãng nào?"]]
    assert not snapshots[2]["history"]


@pytest.mark.parametrize("args", [["--max-requests", "0"], ["--web"], ["--legacy", "--chat"]])
def test_invalid_options_do_not_call_gemini(monkeypatch, args):
    request = Mock()
    monkeypatch.setattr(httpx, "post", request)
    with pytest.raises(SystemExit):
        run(monkeypatch, "--answer", "--backend", "bm25", "--text", QUESTION, *args)
    request.assert_not_called()


@pytest.mark.parametrize("code", [400, 429, 503])
def test_no_retries_or_secrets(monkeypatch, capsys, code):
    request = Mock(return_value=httpx.Response(code, text="offline-credential"))
    monkeypatch.setattr(httpx, "post", request)
    with pytest.raises(SystemExit):
        run(monkeypatch, "--answer", "--backend", "bm25", "--text", QUESTION, "--trace")
    request.assert_called_once()
    output = capsys.readouterr().err
    assert str(code) in output and "offline-credential" not in output


def test_official_web_allowlist(monkeypatch):
    rows = [
        {"title": "Example", "url": url, "description": "Mẫu"}
        for url in (
            "https://www.vietjetair.com/terms",
            "https://vietjetair.com.fake.test/",
            "https://x@vietjetair.com",
            "http://vietnamairlines.com",
            "https://www.vietnamairlines.com:444/",
        )
    ]
    reply = httpx.Response(
        200,
        json={"web": {"results": rows}},
        request=httpx.Request("GET", "https://api.search.brave.com"),
    )
    stub = Mock(return_value=reply)
    monkeypatch.setattr(httpx, "get", stub)
    hits = OfficialSearch("test").search("terms")
    assert [r.url for r in hits] == ["https://www.vietjetair.com/terms"]
    assert stub.call_args.kwargs["follow_redirects"] is False


def comparison(monkeypatch, *args):
    script = CLI.with_name("compare_answers.py")
    monkeypatch.syspath_prepend(str(script.parent))
    monkeypatch.setattr(sys, "argv", [str(script), *args])
    runpy.run_path(str(script), run_name="__main__")


def test_preview_and_budget_opt_in(monkeypatch, capsys):
    monkeypatch.delenv("GEMINI_API_KEY")
    comparison(monkeypatch)
    assert "Xem trước ngoại tuyến" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        comparison(monkeypatch, "--live")


def test_comparison_all_four_modes_and_no_rubric_leak(monkeypatch, capsys):
    sent = []

    def post(url, **kwargs):
        body = kwargs["json"]
        sent.append(body)
        assert "Hỏi một câu làm rõ có ích" not in str(body)
        if len(sent) == 4:
            return response(("finish", {"kind": "clarify", "answer": "Bạn mang vật gì?"}))
        answer = "Bạn muốn hỏi vật gì?"
        if len(sent) == 3:
            answer = json.dumps({"intent": None, "items": [], "unresolved_mentions": ["Vật này"]})
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": answer}]},
                        "finishReason": "STOP",
                        "groundingMetadata": {
                            "groundingChunks": [{"web": {"uri": "https://example.org/"}}]
                        },
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx, "post", post)
    comparison(monkeypatch, "--live", "--case", "uncertain")
    out = capsys.readouterr().out
    for name in ("plain", "google", "legacy", "agent"):
        assert f"### {name}" in out
    assert "https://example.org/" in out and "Bạn mang vật gì?" in out
    assert "tools" not in sent[0] and "googleSearch" in sent[1]["tools"][0]
    assert len(sent) == 4


def test_malformed_gemini_call(monkeypatch, capsys):
    reply = httpx.Response(
        200,
        json={
            "candidates": [
                {"finishReason": "STOP", "content": {"parts": [{"text": "Không có công cụ"}]}}
            ]
        },
    )
    stub = Mock(return_value=reply)
    monkeypatch.setattr(httpx, "post", stub)
    with pytest.raises(SystemExit):
        run(monkeypatch, "--answer", "--strict", "--backend", "bm25", "--text", QUESTION)
    assert "sai định dạng" in capsys.readouterr().err
    stub.assert_called_once()


def router_response(name, args):
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "reasoning_details": [{"data": "test-private-state"}],
                        "tool_calls": [
                            {
                                "type": "function",
                                "id": "id_" + name,
                                "function": {"name": name, "arguments": json.dumps(args)},
                            }
                        ],
                    },
                }
            ],
            "usage": {"total_tokens": 135, "cost": 0.00013754},
        },
    )


@pytest.mark.parametrize("hybrid", [False, True])
def test_openrouter_uses_real_index_with_optional_gemini_embeddings(monkeypatch, capsys, hybrid):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-router-key")
    monkeypatch.setenv("LLM_MODEL", "example/model:free")
    if not hybrid:
        monkeypatch.delenv("GEMINI_API_KEY")

    def post(url, **kwargs):
        if url.endswith(":embedContent"):
            assert hybrid and "test-router-key" not in str(kwargs)
            return httpx.Response(200, json={"embedding": {"values": [1.0] * 768}})
        assert url == "https://openrouter.ai/api/v1/chat/completions"
        assert "offline-credential" not in str(kwargs)
        body = kwargs["json"]
        assert body["model"] == "example/model:free"
        assert "reasoning" not in body
        history = body["messages"]
        assert QUESTION in history[1]["content"]
        assert "sk-or-v1-accidental" not in str(history)
        if len(history) == 2:
            return router_response(
                "search_knowledge",
                {"query": "Thực phẩm trong hành lý xách tay", "baggage_type": "cabin"},
            )
        assert history[-1]["tool_call_id"] == "id_search_knowledge"
        assert json.loads(history[-1]["content"])["matches"][0]["text"]
        return router_response("finish", {"kind": "policy", "answer": "Đối chiếu thử [S1]."})

    monkeypatch.setattr(httpx, "post", post)
    options = ["--backend", "gemini"] if hybrid else []
    run(monkeypatch, "--answer", "--text", QUESTION + " sk-or-v1-accidental", "--trace", *options)
    captured = capsys.readouterr()
    assert "Đối chiếu thử [S1]" in captured.out and "Nguồn đối chiếu" in captured.out
    assert "test-private-state" not in captured.err and "test-router-key" not in captured.err
    assert "sk-or-v1-accidental" not in captured.err
    summary = json.loads(captured.err.splitlines()[-1])
    assert summary["tokens"] == 270 and summary["generation_requests"] == 2
    assert summary["cost_usd"] == pytest.approx(0.00027508)
    assert summary["provider"] == "openrouter" and summary["embedding_requests"] == int(hybrid)


def test_comparison_openrouter_does_not_trigger_google_modes(monkeypatch, capsys):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-router-key")
    monkeypatch.delenv("GEMINI_API_KEY")
    post = Mock(return_value=router_text("Bạn mang vật gì?"))
    monkeypatch.setattr(httpx, "post", post)
    comparison(monkeypatch, "--live", "--case", "uncertain")
    post.assert_called_once()
    out = capsys.readouterr().out
    assert "### agent" in out and "Bạn mang vật gì?" in out and "0.00010000 USD" in out
    assert "Bản thử nghiệm" in out and post.call_args.kwargs["json"]["tool_choice"] == "auto"
    with pytest.raises(SystemExit):
        comparison(monkeypatch, "--live", "--case", "uncertain", "--mode", "google")
    post.assert_called_once()


@pytest.mark.parametrize("args", [[], ["--answer", "--legacy"]])
def test_openrouter_selection_never_silently_runs_gemini_pipeline(monkeypatch, capsys, args):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    post = Mock()
    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(SystemExit):
        run(monkeypatch, "--text", QUESTION, *args)
    assert "OpenRouter" in capsys.readouterr().err
    post.assert_not_called()


def router_text(text):
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": text,
                        "reasoning": "private-model-state",
                    },
                }
            ],
            "usage": {"total_tokens": 75, "cost": 0.0001},
        },
    )


def test_openrouter_preview_fourth_step_answers_without_finish(monkeypatch, capsys):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-router-key")
    monkeypatch.delenv("GEMINI_API_KEY")
    text = "Có được xách theo đồ ăn lên máy bay ngồi ăn không?"
    raw = "Câu trả lời thử chưa có trích dẫn."
    stub = Mock(
        side_effect=[
            router_response("search_knowledge", {"query": "thực phẩm", "baggage_type": "cabin"}),
            router_response("read_document", {"ref": "S1"}),
            router_response("search_knowledge", {"query": "đồ ăn", "baggage_type": "cabin"}),
            router_text(raw),
        ]
    )
    monkeypatch.setattr(httpx, "post", stub)
    run(monkeypatch, "--answer", "--backend", "bm25", "--top-k", "3", "--text", text, "--trace")
    output = capsys.readouterr()
    bodies = [c.kwargs["json"] for c in stub.call_args_list]
    assert [b["tool_choice"] for b in bodies] == ["auto", "auto", "auto", "none"]
    assert all(t["function"]["name"] != "finish" for b in bodies for t in b["tools"])
    final = bodies[-1]["messages"]
    assert text in final[1]["content"]
    assert json.loads(final[3]["content"])["matches"][0]["text"]
    assert "bằng văn bản" in json.loads(final[-1]["content"])["next"]
    assert raw in output.out and "Bản thử nghiệm" in output.out
    assert "private-model-state" not in output.err + output.out
    stats = json.loads(output.err.splitlines()[-1])
    assert stats["generation_requests"] == 4 and stats["embedding_requests"] == 0
    assert stats["cost_usd"] == pytest.approx(3 * 0.00013754 + 0.0001)


def test_openrouter_preview_accepts_first_text_and_strict_is_opt_in(monkeypatch, capsys):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-router-key")
    stub = Mock(side_effect=[router_text("Văn bản trực tiếp."), router_text("Văn bản bị loại.")])
    monkeypatch.setattr(httpx, "post", stub)
    run(monkeypatch, "--answer", "--text", QUESTION)
    assert "Văn bản trực tiếp." in capsys.readouterr().out
    stub.assert_called_once()
    with pytest.raises(SystemExit):
        run(monkeypatch, "--answer", "--text", QUESTION, "--strict")
    assert "Văn bản bị loại" not in capsys.readouterr().out
    assert stub.call_args.kwargs["json"]["tool_choice"] == "required"


def test_gemini_preview_uses_final_text_only_and_hides_internal_parts(monkeypatch, capsys):
    parts = [
        {"text": "private", "thought": True},
        {"text": "Một "},
        {"text": "câu trả lời [S1].", "thoughtSignature": "private"},
    ]
    stub = Mock(
        side_effect=[
            response(("search_knowledge", {"query": "thực phẩm", "baggage_type": "cabin"})),
            httpx.Response(
                200, json={"candidates": [{"content": {"parts": parts}, "finishReason": "STOP"}]}
            ),
        ]
    )
    monkeypatch.setattr(httpx, "post", stub)
    run(
        monkeypatch,
        "--answer",
        "--backend",
        "bm25",
        "--text",
        QUESTION,
        "--max-requests",
        "2",
        "--trace",
    )
    output = capsys.readouterr()
    assert "Một câu trả lời [S1]." in output.out and "Nguồn đối chiếu" in output.out
    assert "private" not in output.out + output.err
    bodies = [c.kwargs["json"] for c in stub.call_args_list]
    assert [b["toolConfig"]["functionCallingConfig"]["mode"] for b in bodies] == ["AUTO", "NONE"]
