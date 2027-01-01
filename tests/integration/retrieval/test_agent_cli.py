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
            tools = {fn["name"]: fn for fn in body["tools"][0]["functionDeclarations"]}
            assert "lookup_ontology" not in tools
            system = body["systemInstruction"]["parts"][0]["text"]
            assert "Cây Ontology kèm số nút." in system
            meal = next(int(line.split()[0]) for line in system.splitlines() if line.endswith(" Ăn uống đồ tự mang"))
            food = next(int(line.split()[0]) for line in system.splitlines() if line.endswith(" Thực phẩm"))
            return response(
                (
                    "research",
                    {
                        "nodes": [meal],
                        "questions": ["Quy định dùng thực phẩm tự mang trên chuyến bay?",
                                      "Food brought by passengers for on-board consumption"],
                        "baggage_type": "cabin",
                        "scope": "airline",
                    },
                ),
                (
                    "research",
                    {
                        "nodes": [food], "baggage_type": "cabin",
                        "questions": ["Quy định mang đồ ăn?", "Thực phẩm trong hành lý xách tay"],
                    },
                ),
            )
        history = body["contents"]
        assert history[1]["parts"][0]["thoughtSignature"] == "signature-private"
        results = [r["functionResponse"] for r in history[2]["parts"]]
        assert [r["id"] for r in results] == ["0", "1"]
        assert all(r["response"]["matches"] for r in results)
        assert [r["response"]["research_hints"]["paths"] for r in results] == [
            [["Nghiệp vụ", "Sử dụng trên chuyến bay", "Ăn uống đồ tự mang"]],
            [["Vật phẩm", "Thực phẩm"]],
        ]
        assert "Cây Ontology kèm số nút." not in str(body)
        assert "text" in results[0]["response"]["matches"][0]
        return response(
            ("finish", {"kind": "policy", "answer": "Nội dung tổng hợp cho hành khách " + results[0]["response"]["matches"][0]["citation"] + "."})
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
    assert events[-1]["embedding_requests"] == (5 if backend == "gemini" else 0)
    origins = [s["origin"] for s in events[-1]["searches"] if not s["origin"].startswith("expanded/")]
    assert origins == ["user", "agent/general", "agent/specific", "agent/general", "agent/specific"]


def test_read_document_real_adjacent_chunks(monkeypatch, capsys):
    def post(url, **kwargs):
        h = kwargs["json"]["contents"]
        if len(h) == 1:
            return response(
                (
                    "research",
                    {
                        "nodes": [], "group": "Ăn uống trên chuyến bay",
                        "questions": ["Quy định dùng thực phẩm tự mang trên chuyến bay?",
                                      "Food brought by passengers for on-board consumption"],
                        "baggage_type": "cabin",
                        "scope": "airline",
                        "carrier": "VJ",
                    },
                )
            )
        last = h[-1]["parts"][0]["functionResponse"]["response"]
        if len(h) == 3:
            assert "VJ" in last["matches"][0]["carriers"]
            original = last["matches"][0]
            adjacent = original.get("next") or original["previous"]
            assert adjacent["summary"] and "text" not in adjacent
            return response(("read", {"refs": [adjacent["ref"]]}))
        assert last["matches"] and all("VJ" in row["carriers"] for row in last["matches"])
        for row in last["matches"]:
            assert row["begin"] == r"<\beginchunk{" + row["ref"] + "}>"
            assert row["end"] == "</endchunk{" + row["ref"] + "}>"
        return response(("finish", {"kind": "policy", "answer": "Đọc thêm " + row["citation"] + "."}))

    monkeypatch.setattr(httpx, "post", post)
    run(monkeypatch, "--answer", "--backend", "bm25", "--text", QUESTION, "--top-k", "1")
    captured = capsys.readouterr()
    assert "Đọc thêm [D" in captured.out and "vietjetair.com" in captured.out
    assert "query" not in captured.err


def test_chat_is_session_scoped(monkeypatch, capsys):
    messages = iter(["Câu thứ hai", "/reset", "Câu thứ ba", "/exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(messages))
    snapshots = []

    def post(url, **kwargs):
        snapshots.append([
            (item["role"], item["parts"][0]["text"]) for item in kwargs["json"]["contents"]
        ])
        return response(("finish", {"kind": "clarify", "answer": "Bạn đi hãng nào?"}))

    monkeypatch.setattr(httpx, "post", post)
    run(monkeypatch, "--chat", "--backend", "bm25", "--text", "Câu đầu tiên")
    assert "Đã bắt đầu phiên mới" in capsys.readouterr().out
    assert snapshots[1] == [
        ("user", "Câu đầu tiên"), ("model", "Bạn đi hãng nào?"), ("user", "Câu thứ hai")
    ]
    assert snapshots[2] == [("user", "Câu thứ ba")]


@pytest.mark.parametrize("args", [
    ["--max-requests", "0"], ["--web"], ["--legacy", "--chat"],
    ["--capability", "baggage_check", "--web"],
    ["--capability", "baggage_packing_advice"],
    ["--capability", "baggage_allowance", "--legacy"],
])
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


@pytest.mark.parametrize("provider", ["gemini", "openrouter"])
def test_follow_up_payload_includes_violin_passage_once_and_resets(monkeypatch, capsys, provider):
    monkeypatch.setenv("LLM_PROVIDER", provider)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-router-key")
    messages = iter(["Em muốn mang lên khoang ạ.", "/reset", "Câu mới", "/exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(messages))
    query = {
        "nodes": [], "group": "Nhạc cụ cồng kềnh",
        "questions": ["Quy định vận chuyển nhạc cụ", "Nhạc cụ đặt trên ghế hành khách Vietnam Airlines"],
        "carrier": "VN", "country": "VN", "baggage_type": "cabin",
    }
    calls = iter([
        ("research", query),
        ("finish", {"kind": "clarify", "answer": "Bạn muốn để đàn ở đâu?"}),
        ("research", query),
        ("finish", {"kind": "policy", "answer": "Xem điều kiện."}),
        ("finish", {"kind": "clarify", "answer": "Bạn muốn mang gì?"}),
    ])
    sent = []

    def result(message):
        if provider == "openrouter":
            return json.loads(message["content"])
        return message["parts"][0]["functionResponse"]["response"]

    def post(url, **kwargs):
        body = kwargs["json"]
        call = next(calls)
        assert ("Cây Ontology kèm số nút." in str(body)) == (len(sent) in (0, 2, 4))
        if len(sent) == 3:
            call[1]["answer"] = "Xem điều kiện " + result(sent[1][-1])["matches"][0]["citation"] + "."
        if provider == "openrouter":
            sent.append(body["messages"])
            return router_response(*call)
        sent.append(body["contents"])
        return response(call)

    monkeypatch.setattr(httpx, "post", post)
    run(monkeypatch, "--chat", "--strict", "--backend", "bm25", "--compact-results",
        "--top-k", "1", "--text", "Em mang đàn violin dài 80 cm bay Vietnam Airlines.")
    assert "Xem điều kiện [D" in capsys.readouterr().out
    assert len(sent) == 5

    first, = result(sent[1][-1])["matches"]
    assert "trên ghế" in first["text"] and first["ref"].startswith("C")
    prompt = sent[2][-1]
    text = prompt["content"] if provider == "openrouter" else prompt["parts"][0]["text"]
    restored, = json.loads(text.split("\n\nDữ liệu phiên: ")[1])["passages"]
    assert restored["text"] == first["text"] and restored["ref"] == first["ref"]
    assert "chunk_id" not in restored
    assert "test-private-state" not in str(sent[2]) and "signature-private" not in str(sent[2])
    assert result(sent[3][-1])["matches"] == [{"ref": first["ref"], "already_shown": True}]
    assert all("passages" not in str(m) for m in sent[4] if m["role"] == "user")
    # The new question gets a fresh catalog. No old passenger text or selections survive.
    assert "violin" not in str([m for m in sent[4] if m["role"] != "system"])
    assert "80 cm" not in str(sent[4]) and "Nhạc cụ cồng kềnh" not in str(sent[4])


@pytest.mark.parametrize("provider", ["gemini", "openrouter"])
def test_session_tools_follow_baggage_updates(monkeypatch, provider):
    monkeypatch.setenv("LLM_PROVIDER", provider)
    if provider == "openrouter":
        monkeypatch.setenv("OPENROUTER_API_KEY", "test-router-key")
    piece = {"name": "A", "baggage_type": "cabin"}
    calls = iter([
        ("update_baggage", piece),
        ("update_baggage", {**piece, "remove": True}),
        ("finish", {"kind": "inventory", "answer": "Đã bỏ kiện A."}),
    ])
    offered = []

    def post(url, **kwargs):
        tools = kwargs["json"]["tools"]
        call = next(calls)
        if provider == "openrouter":
            offered.append({t["function"]["name"] for t in tools})
            return router_response(*call)
        offered.append({f["name"] for f in tools[0]["functionDeclarations"]})
        return response(call)

    monkeypatch.setattr(httpx, "post", post)
    run(monkeypatch, "--answer", "--strict", "--backend", "bm25", "--text", "Thêm rồi xóa A.")
    assert ["get_baggage" in names for names in offered] == [False, True, False]
    assert all("get_flight_context" not in names and "update_baggage" in names for names in offered)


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
                "research",
                {
                    "nodes": [], "group": "Đồ ăn", "baggage_type": "cabin",
                    "questions": ["Quy định mang đồ ăn?", "Thực phẩm trong hành lý xách tay"],
                },
            )
        assert history[-1]["tool_call_id"] == "id_research"
        assert json.loads(history[-1]["content"])["matches"][0]["text"]
        return router_response("finish", {"kind": "policy", "answer": "Đối chiếu thử " + json.loads(history[-1]["content"])["matches"][0]["citation"] + "."})

    monkeypatch.setattr(httpx, "post", post)
    options = ["--backend", "gemini"] if hybrid else []
    run(monkeypatch, "--answer", "--text", QUESTION + " sk-or-v1-accidental", "--trace", *options)
    captured = capsys.readouterr()
    assert "Đối chiếu thử [D" in captured.out and "Nguồn đối chiếu" in captured.out
    assert "test-private-state" not in captured.err and "test-router-key" not in captured.err
    assert "sk-or-v1-accidental" not in captured.err
    summary = json.loads(captured.err.splitlines()[-1])
    assert summary["tokens"] == 270 and summary["generation_requests"] == 2
    assert summary["cost_usd"] == pytest.approx(0.00027508)
    assert summary["provider"] == "openrouter" and summary["embedding_requests"] == (3 if hybrid else 0)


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


@pytest.mark.parametrize("provider", ["openrouter", "gemini"])
def test_model_input_contains_only_one_copy_of_each_chunk(monkeypatch, provider):
    monkeypatch.setenv("LLM_PROVIDER", provider)
    if provider == "openrouter":
        monkeypatch.setenv("OPENROUTER_API_KEY", "test-router-key")
    requests = []

    def post(url, **kwargs):
        body = kwargs["json"]
        if provider == "openrouter":
            results = [json.loads(m["content"]) for m in body["messages"] if m["role"] == "tool"]
        else:
            results = [
                p["functionResponse"]["response"]
                for msg in body["contents"] for p in msg["parts"] if "functionResponse" in p
            ]
        requests.append(results)
        if not results:
            name = "research"
            args = {
                "nodes": [], "group": "Chất lỏng", "country": "VN",
                "questions": ["Quy định chất lỏng", "Điều 49 mang chất lỏng chuyến bay quốc tế"],
                "scope": "regulation", "baggage_type": "cabin",
            }
        else:
            row = results[0]["matches"][0]
            excerpts = [
                chunk["text"] for r in results for key in ("matches", "passages")
                for chunk in r.get(key, []) if "text" in chunk
            ]
            assert excerpts.count(row["text"]) == 1
            if len(results) == 1:
                name, args = "read", {"refs": [row["doc_ref"]]}
            elif len(results) == 2:
                assert row["section_ref"] in {h["ref"] for h in results[1]["documents"][0]["outline"]}
                name, args = "read", {"refs": [row["section_ref"]]}
            else:
                name, args = "finish", {"kind": "policy", "answer": "Đã xem " + row["citation"] + "."}
        return router_response(name, args) if provider == "openrouter" else response((name, args))

    monkeypatch.setattr(httpx, "post", post)
    run(monkeypatch, "--answer", "--strict", "--backend", "bm25", "--top-k", "1",
        "--compact-results", "--text", "Tìm Điều 49.")
    assert len(requests) == 4
    _, docs, sections = requests[-1]
    doc, section = docs["documents"][0], sections["sections"][0]
    assert doc["outline"] and doc["summary"] and section["chunks"] and section["summary"]
    assert all("passages" not in entry for entry in (doc, section))
    assert all("text" not in item and item["summary"] for item in section["chunks"])


def test_openrouter_preview_eighth_step_keeps_evidence_without_advertising_tools(monkeypatch, capsys):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-router-key")
    monkeypatch.delenv("GEMINI_API_KEY")
    text = "Có được xách theo đồ ăn lên máy bay ngồi ăn không?"
    raw = "Câu trả lời thử chưa có trích dẫn."
    stub = Mock(
        side_effect=[
            router_response("research", {
                "nodes": [], "group": "Thực phẩm", "baggage_type": "cabin",
                "questions": ["Thực phẩm được mang theo?", "Đồ ăn tự mang trên máy bay?"],
            }),
            *(router_response("research", {"questions": [f"nhóm {i}", f"câu hỏi {i}"]}) for i in range(5)),
            router_response("research", {"questions": ["Quy định thực phẩm?", "Đồ ăn trong hành lý xách tay?"], "baggage_type": "cabin"}),
            router_text(raw),
        ]
    )
    monkeypatch.setattr(httpx, "post", stub)
    run(monkeypatch, "--answer", "--backend", "bm25", "--top-k", "3", "--text", text, "--trace")
    output = capsys.readouterr()
    bodies = [c.kwargs["json"] for c in stub.call_args_list]
    assert [b["tool_choice"] for b in bodies[:-1]] == ["auto"] * 7
    assert all(b["reasoning"] == {"effort": "high"} for b in bodies[:-1])
    assert bodies[-1]["reasoning"] == {"enabled": False}
    assert all(b["tools"] for b in bodies[:-1])
    assert all(t["function"]["name"] != "finish" for b in bodies[:-1] for t in b["tools"])
    assert "tools" not in bodies[-1] and "tool_choice" not in bodies[-1]
    final = bodies[-1]["messages"]
    assert [m["role"] for m in final] == ["system", "user"]
    research = bodies[0]["messages"][0]["content"]
    assert "tra cứu trong kho" in research and "Chỉ tra bằng từ khóa" not in research
    assert "Không đưa thông tin định danh cá nhân" in research
    assert "Đọc thêm khi" in bodies[0]["messages"][0]["content"]
    assert "Cây Ontology kèm số nút." in research
    assert all("Cây Ontology kèm số nút." not in str(body) and "Nhạc cụ dây" not in str(body)
               for body in bodies[1:])
    assert all("Thực phẩm" in str(body["messages"]) for body in bodies[1:])
    assert "tool_calls" in str(bodies[-2]["messages"]) and "test-private-state" in str(bodies[-2])
    assert all(s not in str(final) for s in (
        "tool_calls", "tool_call_id", "test-private-state", "reasoning_details",
        "read_document", "research", "search_knowledge", "Đọc thêm khi", "công cụ", "section_ref", "read_neighbours",
    ))
    assert "bằng văn bản" in final[0]["content"] and "citation" in final[0]["content"]
    question, payload = final[1]["content"].split("\n\nDữ liệu phiên: ")
    assert question == text
    assert json.loads(payload)["selected_branches"] == {
        "navigation_only": True, "branches": [{"paths": [], "group": "Thực phẩm"}],
    }
    passages = json.loads(payload)["passages"]
    assert len(passages) == len({p["ref"] for p in passages})
    original = json.loads(bodies[1]["messages"][-1]["content"])["matches"][0]
    assert passages[0]["pages_ref"] == original["pages_ref"]
    assert passages[0]["text"] == original["text"] and passages[0]["ref"] == original["ref"]
    assert raw in output.out and "Bản thử nghiệm" in output.out
    assert "private-model-state" not in output.err + output.out
    stats = json.loads(output.err.splitlines()[-1])
    assert stats["generation_requests"] == 8 and stats["embedding_requests"] == 0
    assert stats["cost_usd"] == pytest.approx(7 * 0.00013754 + 0.0001)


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
    def post(url, **kwargs):
        body = kwargs["json"]
        if "tools" in body:
            return response(("research", {
                "nodes": [], "group": "Thực phẩm", "baggage_type": "cabin",
                "questions": ["Thực phẩm được mang theo?", "Đồ ăn tự mang trên máy bay?"],
            }))
        payload = body["contents"][0]["parts"][0]["text"].split("\n\nDữ liệu phiên: ")[1]
        citation = json.loads(payload)["passages"][0]["citation"]
        parts = [
            {"text": "hidden-provider-data-7d11", "thought": True},
            {"text": "Một "},
            {"text": f"câu trả lời {citation}.", "thoughtSignature": "hidden-provider-data-7d11"},
        ]
        return httpx.Response(
            200, json={"candidates": [{"content": {"parts": parts}, "finishReason": "STOP"}]}
        )

    stub = Mock(side_effect=post)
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
    assert "Một câu trả lời [D" in output.out and "Nguồn đối chiếu" in output.out
    assert "hidden-provider-data-7d11" not in output.out + output.err
    bodies = [c.kwargs["json"] for c in stub.call_args_list]
    assert len(bodies) == 2
    assert bodies[0]["tools"] and bodies[0]["toolConfig"]["functionCallingConfig"]["mode"] == "AUTO"
    assert "tools" not in bodies[1] and "toolConfig" not in bodies[1]
    final = bodies[1]
    assert len(final["contents"]) == 1
    assert "functionResponse" not in str(final) and "functionCall" not in str(final)
    assert "signature-private" not in str(final)
    assert "bằng văn bản" in str(final["systemInstruction"]) and "công cụ" not in str(final)
    prompt = final["contents"][0]["parts"][0]["text"]
    question, evidence = prompt.split("\n\nDữ liệu phiên: ")
    assert question == QUESTION and json.loads(evidence)["passages"][0]["ref"].startswith("C")


def test_gemini_parallel_clarification_has_no_research_or_final_tools(monkeypatch, capsys):
    sent = []

    def post(url, **kwargs):
        body = kwargs["json"]
        sent.append(body)
        content = (
            '{"route":"clarify","focus":"Chưa biết vật phẩm"}'
            if len(sent) == 1 else "Bạn muốn mang vật gì?"
        )
        return httpx.Response(200, json={
            "candidates": [{"content": {"role": "model", "parts": [{"text": content}]},
                            "finishReason": "STOP"}],
            "usageMetadata": {"totalTokenCount": 17},
        })

    monkeypatch.setattr(httpx, "post", post)
    run(monkeypatch, "--answer", "--backend", "bm25", "--pipeline", "parallel",
        "--diagnostic", "--text", "Cái này mang lên được chứ?")
    output = capsys.readouterr()
    assert "Bạn muốn mang vật gì?" in output.out and len(sent) == 2
    assert "tools" not in sent[-1] and "toolConfig" not in sent[-1]
    assert len(sent[-1]["contents"]) == 1
    assert "34 token" in output.err and "0 lượt embedding" in output.err
    assert "Hội thoại" in output.err and "Lập kế hoạch" not in output.err


def test_assistant_default_chat_remembers_answers_until_reset(monkeypatch, capsys):
    from flight_baggage_agent.__main__ import main

    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-credential")
    monkeypatch.setattr(sys, "argv", ["flight-baggage-agent", "--no-request-limit", "--diagnostic"])
    turns = iter(["Mang cái này được không?", "Là một chai.", "/reset", "Xin chào", "/exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(turns))
    history = []

    def post(url, **kwargs):
        messages = kwargs["json"]["messages"]
        if "Chọn hướng" in messages[0]["content"]:
            history.append([m["content"] for m in messages[1:-1]])
            content = '{"route":"clarify","focus":"Chưa rõ vật phẩm"}'
        else:
            content = "Bạn mang gì?"
        return httpx.Response(200, json={
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
            "usage": {"total_tokens": 12, "cost": 0.001},
        })

    monkeypatch.setattr(httpx, "post", post)
    main()
    output = capsys.readouterr()
    assert history == [[], ["Mang cái này được không?", "Bạn mang gì?"], []]
    assert "Đã bắt đầu phiên mới" in output.out
    assert output.err.count("không giới hạn lượt sinh") == 3


def test_service_flag_reaches_agent(monkeypatch):
    def post(url, **kwargs):
        body = kwargs["json"]
        names = {fn["name"] for fn in body["tools"][0]["functionDeclarations"]}
        assert "research" in names and "calculate_baggage" not in names
        return response(("finish", {"kind": "clarify", "answer": "Bạn mang vật gì?"}))

    monkeypatch.setattr(httpx, "post", post)
    run(monkeypatch, "--answer", "--strict", "--backend", "bm25",
        "--capability", "baggage_check", "--text", QUESTION)


@pytest.mark.parametrize("provider", ["gemini", "openrouter"])
def test_single_retires_full_tree_immediately_after_selecting_parent(monkeypatch, capsys, provider):
    monkeypatch.setenv("LLM_PROVIDER", provider)
    if provider == "openrouter":
        monkeypatch.setenv("OPENROUTER_API_KEY", "test-router-key")
    requests = []
    pair = ["Khi nào hành khách cần mua thêm ghế để mang nhạc cụ dây lên khoang?",
            "Tôi có cần mua thêm ghế để mang đàn nyckelharpa dài 80 cm lên khoang không?"]

    def post(url, **kwargs):
        body = kwargs["json"]
        requests.append(body)
        if provider == "openrouter":
            assert url.endswith("/chat/completions")
            tools = [t["function"] for t in body["tools"]]
            history = body["messages"]
            system = history[0]["content"]
            result = json.loads(history[-1]["content"]) if len(requests) > 1 else {}
        else:
            assert url.endswith(":generateContent")
            tools = body["tools"][0]["functionDeclarations"]
            history = body["contents"]
            system = body["systemInstruction"]["parts"][0]["text"]
            result = history[-1]["parts"][0].get("functionResponse", {}).get("response", {})
        names = {fn["name"] for fn in tools}
        assert "lookup_ontology" not in names
        fn = next(fn for fn in tools if fn["name"] == "research")
        schema = fn["parameters" if provider == "openrouter" else "parametersJsonSchema"]
        # The same intent guidance must reach the model before and after selection.
        assert "trích nguyên văn phần lời khách" in system
        assert "hai câu hỏi hoàn chỉnh bằng ngôn ngữ tự nhiên" in system
        assert "giữ đúng điều khách hỏi" in system
        assert "cùng giữ đúng ý định của khách" in schema["properties"]["questions"]["description"]
        assert "giữ nguyên hành động cần xác minh" in schema["properties"]["questions"]["description"]
        assert "mua thêm ghế" not in system[system.index("trích nguyên văn phần lời khách"):]
        if len(requests) == 1:
            assert "nodes" in schema["required"] and "group" in schema["properties"]
            assert "Cây Ontology kèm số nút." in system and "nyckelharpa" not in system
            assert "Sản phẩm vệ sinh" in system and "đàn violin" in system
            number = next(int(line.split()[0]) for line in system.splitlines() if line.endswith(" Nhạc cụ dây"))
            call = ("research", {"questions": pair, "nodes": [number], "carrier": "VN", "baggage_type": "cabin"})
        else:
            assert len(requests) == 2 and "read" in names
            assert {"nodes", "group"}.isdisjoint(schema["properties"])
            assert "Cây Ontology kèm số nút." not in str(body) and "Sản phẩm vệ sinh" not in str(body)
            assert "nyckelharpa" in str(history)
            assert result["research_hints"]["paths"] == [["Vật phẩm", "Nhạc cụ và thiết bị biểu diễn", "Nhạc cụ dây"]]
            citation = result["matches"][0]["citation"]
            call = ("finish", {"kind": "policy", "answer": "Xem điều kiện " + citation + "."})
        return router_response(*call) if provider == "openrouter" else response(call)

    monkeypatch.setattr(httpx, "post", post)
    run(monkeypatch, "--answer", "--pipeline", "single", "--strict", "--diagnostic",
        "--backend", "bm25", "--text",
        "Em bay Vietnam Airlines, có cần mua thêm ghế để mang đàn nyckelharpa dài 80 cm lên khoang không?")
    output = capsys.readouterr()
    assert len(requests) == 2 and "Xem điều kiện [D" in output.out
    assert "Nhạc cụ và thiết bị biểu diễn › Nhạc cụ dây" in output.err and all(q in output.err for q in pair)
