"""Exercise the live benchmark path against real indexes and offline HTTP replies."""

import base64
import csv
import importlib.util
import json
import sys
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def runner(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts/dev"))
    spec = importlib.util.spec_from_file_location("bench", ROOT / "scripts/dev/bench.py")
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "router-test-secret")
    monkeypatch.setenv("LLM_MODEL", "example/model")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("RERANK_ENABLED", raising=False)
    monkeypatch.setattr(httpx.Client, "send", Mock(side_effect=AssertionError("No network")))
    bench.RUNS = tmp_path

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["bench", *map(str, args)])
        return bench.main()

    return run


def reply(search=False, *, research=True, citation="[D1, tr. 1]"):
    message = {
        "role": "assistant",
        "reasoning_details": [{"data": "private-details"}],
        "content": f"Đã xem {citation}. router-test-secret",
    }
    if search:
        message.update(
            content=None,
            tool_calls=[
                {
                    "type": "function",
                    "id": "id_1",
                    "function": {
                        "name": "research" if research else "search_knowledge",
                        "arguments": json.dumps(
                            {
                                "nodes": [], "group": "Thực phẩm",
                                "questions": ["Điều kiện vận chuyển thực phẩm?",
                                              "Có được mang đồ ăn trong hành lý xách tay không?"],
                            }
                            if research else
                            {"query": "Thực phẩm trong hành lý xách tay", "baggage_type": "cabin"}
                        ),
                    },
                }
            ],
        )
    return httpx.Response(
        200,
        json={
            "model": "example/model",
            "id": "gen-1797562201-xyz123",
            "provider": "test-provider",
            "choices": [{"finish_reason": "tool_calls" if search else "stop", "message": message}],
            "usage": {
                "prompt_tokens": 72,
                "completion_tokens": 13,
                "total_tokens": 85,
                "cost": 0.00013754,
            },
        },
    )


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_independent_questions_and_trace(runner, monkeypatch, tmp_path):
    sent = []

    def post(url, **kwargs):
        assert url.endswith("/chat/completions")
        history = kwargs["json"]["messages"]
        if len(history) == 2:
            assert [m["role"] for m in history] == ["system", "user"]
            sent.append(history[1]["content"])
            return reply(search=True)
        assert len(history) == 4 and json.loads(history[-1]["content"])["matches"][0]["text"]
        return reply(citation=json.loads(history[-1]["content"])["matches"][0]["citation"])

    monkeypatch.setattr(httpx, "post", post)
    assert runner() == 0
    (folder,) = tmp_path.iterdir()
    assert json.loads((folder / "manifest.json").read_text())["config"]["max_requests"] == 8
    cases = (folder / "questions.txt").read_text().splitlines()
    assert len(cases) == len(set(cases)) == len(sent) == 30
    assert sent[0] == cases[0] and "78 × 49 × 31" in sent[-1]
    assert "CO₂" in sent[27]
    rows = lines(folder / "results.jsonl")
    assert [r["question"] for r in rows] == cases
    assert [r["sent_question"] for r in rows] == sent
    assert all(r["generation_requests"] == 2 and r["embedding_requests"] == 0 for r in rows)
    assert all(
        r["answer"]["kind"] == "draft"
        and next(iter(r["answer"]["citations"].values()))["chunk_id"] in r["shown"].values()
        for r in rows
    )
    assert rows[24]["prompt_changed"] == (sent[24] != cases[24])
    assert cases[24] in (folder / "report.md").read_text()
    assert len(list(csv.DictReader((folder / "attempts.csv").open(encoding="utf-8-sig")))) == 30
    metrics = json.loads((folder / "summary.json").read_text())
    assert metrics["answered"] == 30 and metrics["tokens"] == 60 * 85
    assert metrics["reported_cost_usd"] == pytest.approx(60 * 0.00013754)
    assert metrics["unknown_cost_attempts"] == 0
    trace = lines(folder / "01/bm25/try-001/trace.jsonl")
    assert trace[0]["instructions"] and trace[0]["functions"]
    assert trace[1]["input"]["question"] == cases[0]
    assert trace[2]["generation"]["usage"]["prompt_tokens"] == 72
    assert trace[2]["generation"]["id"] == "gen-1797562201-xyz123"
    assert trace[3]["calls"][0]["name"] == "research"
    plan = next(e for e in trace if e.get("stage") == "single_plan")
    assert len(plan["questions"]) == 2
    search = next(e["retrieval"] for e in trace if "retrieval" in e
                  and e["retrieval"]["query"]["query_id"] == "agent/specific")
    assert search["retrieval_mode"] == "bm25_only" and len(search["hits"]) == 3
    assert search["hits"][0]["bm25_score"] > 0 and "expanded_terms" in search
    assert not any(fn["name"].startswith("read_") for fn in trace[0]["functions"])
    assert any(fn["name"] == "read" for e in trace[1:] for fn in e.get("functions", []))
    second = next(event for event in trace if event.get("request") == 2)
    original = second["input"][0]["matches"][0]
    visible = second["model_input"][0]["matches"][0]
    assert original["text"] and original["text"] == visible["text"]
    assert visible["begin"] == r"<\beginchunk{" + visible["ref"] + "}>"
    assert visible["end"] == "</endchunk{" + visible["ref"] + "}>"
    assert trace[-1]["answer"] == "Đã xem " + visible["citation"] + ". …"
    for path in folder.rglob("*"):
        if path.is_file():
            text = path.read_text()
            assert "private-details" not in text and "router-test-secret" not in text
    assert runner("--resume", folder) == 0
    assert len(sent) == 30


def test_preflight_and_hybrid_fallback(runner, monkeypatch, tmp_path):
    post = Mock()
    monkeypatch.setattr(httpx, "post", post)
    assert runner("--dry-run") == 0
    assert runner("--backend", "both") == 2
    assert not list(tmp_path.iterdir())
    post.assert_not_called()
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-secret")
    post.side_effect = [
        reply(True, research=False),
        reply(),
        reply(True, research=False),
        httpx.Response(429),
        reply(),
        reply(True, research=False),
        reply(),
        reply(True, research=False),
        httpx.Response(200, json={"embedding": {"values": [1.0] * 768}}),
        reply(),
    ]
    assert runner("--backend", "both", "--limit", 2, "--retrieval", "baseline",
                  "--search-tool", "search_knowledge") == 0
    (folder,) = tmp_path.iterdir()
    rows = lines(folder / "results.jsonl")
    assert [r["modes"] for r in rows] == [
        ["bm25_only"],
        ["bm25_fallback"],
        ["bm25_only"],
        ["hybrid"],
    ]
    assert [r["embedding_requests"] for r in rows] == [0, 1, 0, 1]
    assert rows[1]["retrievals"][0]["fallback_reason"] == "query_encoder_unavailable"
    assert "429" in (folder / "01/gemini/try-001/trace.jsonl").read_text()
    assert "phải dùng BM25" in (folder / "report.md").read_text()
    assert post.call_count == 10


@pytest.mark.parametrize("failure", [httpx.Response(402, text="private-body"), KeyboardInterrupt()])
def test_resume_preserves_attempts_and_counts_partial_usage(runner, monkeypatch, tmp_path, failure):
    post = Mock(side_effect=[reply(), reply(True), failure, reply(), reply()])
    monkeypatch.setattr(httpx, "post", post)
    assert runner("--limit", 3) == 1
    (folder,) = tmp_path.iterdir()
    saved = folder / "02/bm25/try-001"
    first = (saved / "result.json").read_text()
    assert json.loads(first)["status"] in ("interrupted", "error")
    assert json.loads(first)["tokens"] == 85 and not json.loads(first)["cost_complete"]
    assert "private-body" not in (saved / "trace.jsonl").read_text()
    assert runner("--resume", folder, "--top-k", 9) == 2
    assert post.call_count == 3
    assert runner("--resume", folder) == 0 and post.call_count == 5
    assert (saved / "result.json").read_text() == first
    assert (folder / "02/bm25/try-002/result.json").exists()
    metrics = json.loads((folder / "summary.json").read_text())
    assert metrics["attempts"] == 4 and metrics["answered"] == 3
    assert metrics["unknown_cost_attempts"] == 1 and metrics["tokens"] == 85 * 4
    assert len(lines(folder / "results.jsonl")) == 3


def test_nonfatal_error_continues_without_guessing_cost(runner, monkeypatch, tmp_path):
    monkeypatch.setattr(httpx, "post", Mock(side_effect=[httpx.Response(503), reply()]))
    assert runner("--limit", 2) == 1
    (folder,) = tmp_path.iterdir()
    failed, ok = lines(folder / "results.jsonl")
    assert failed["reported_cost_usd"] is None and "503" in failed["error"]
    assert ok["status"] == "ok"


def test_openrouter_embedding_bench_separates_cost_and_navigation(runner, monkeypatch, tmp_path):
    def post(url, **kwargs):
        if url.endswith("/embeddings"):
            assert kwargs["json"]["model"] == "baai/bge-m3"
            return httpx.Response(
                200,
                json={
                    "model": "BAAI/bge-m3",
                    "data": [{"index": 0, "embedding": [1.0] * 1024}],
                    "usage": {"cost": 0.000001, "prompt_tokens": 6},
                },
            )
        assert url.endswith("/chat/completions")
        names = {t["function"]["name"] for t in kwargs["json"]["tools"]}
        assert "research" in names and "search_knowledge" not in names
        return reply(search=len(kwargs["json"]["messages"]) == 2, research=True)

    monkeypatch.setattr(httpx, "post", post)
    assert runner("--backend", "openrouter", "--limit", "1") == 0
    (folder,) = tmp_path.iterdir()
    (row,) = lines(folder / "results.jsonl")
    assert row["embedding_requests"] == 3 and row["embedding_cost_usd"] == pytest.approx(0.000003)
    assert set(row["modes"]) == {"hybrid"}
    assert [r["query"]["query_id"] for r in row["retrievals"][:3]] == [
        "user", "agent/general", "agent/specific",
    ]
    assert row["retrievals"][0]["query"]["level"] == "auto"
    assert row["retrievals"][0]["hits"][0]["level_scores"]
    trace = (folder / "01/openrouter/try-001/trace.jsonl").read_text()
    assert "router-test-secret" not in trace and "[1.0, 1.0, 1.0" not in trace


def test_compact_bench_records_full_and_visible_inputs(runner, monkeypatch, tmp_path):
    post = Mock(side_effect=[reply(True), reply()])
    monkeypatch.setattr(httpx, "post", post)
    assert runner("--limit", "1", "--compact-results", "--no-document-context") == 0
    (folder,) = tmp_path.iterdir()
    config = json.loads((folder / "manifest.json").read_text())["config"]
    assert config["compact_results"] and not config["document_context"]
    records = lines(folder / "01/bm25/try-001/trace.jsonl")
    second = next(r for r in records if r.get("request") == 2)
    sent = json.loads(post.call_args.kwargs["json"]["messages"][-1]["content"])
    assert "documents" not in sent and "chunk_id" not in sent["matches"][0]
    assert second["model_input"] == [sent] and second["input"][0]["matches"][0]["chunk_id"]
    assert runner("--resume", folder) == 0
    assert runner("--resume", folder, "--no-compact-results") == 2
    assert post.call_count == 2


def test_rerank_is_optional_costed_and_locked_on_resume(runner, monkeypatch, tmp_path):
    monkeypatch.setenv("RERANK_ENABLED", "true")
    monkeypatch.setenv("RERANK_CANDIDATES", "5")
    monkeypatch.setenv("RERANK_MODEL", "test/rank")

    def post(url, **kwargs):
        payload = kwargs["json"]
        if url.endswith("/embeddings"):
            return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0] * 1024}]})
        if url.endswith("/rerank"):
            assert len(payload["documents"]) == payload["top_n"] == 5
            assert payload["model"] == "test/rank"
            return httpx.Response(200, json={
                "results": [{"index": i, "relevance_score": i / 10} for i in reversed(range(5))],
                "usage": {"cost": 0.0002},
            })
        names = [s["function"]["name"] for s in payload["tools"]]
        assert "search_knowledge" in names and "research" not in names
        return reply(search=len(payload["messages"]) == 2, research=False)

    monkeypatch.setattr(httpx, "post", post)
    assert runner("--backend", "openrouter", "--search-tool", "search_knowledge", "--limit", "1") == 0
    (folder,) = tmp_path.iterdir()
    totals = json.loads((folder / "summary.json").read_text())
    assert totals["rerank_requests"] == 2 and totals["rerank_failures"] == 0
    assert totals["rerank_cost_usd"] == 0.0004 and totals["rerank_unknown_cost"] == 0
    (row,) = lines(folder / "results.jsonl")
    assert [h["rerank_score"] for h in row["retrievals"][0]["hits"]] == [0.4, 0.3, 0.2]
    assert runner("--resume", folder) == 0
    monkeypatch.setenv("RERANK_ENABLED", "false")
    assert runner("--resume", folder) != 0


@pytest.mark.parametrize("entrypoint", ["bench", "assistant", "image"])
def test_parallel_bench_uses_real_hybrid_indexes_and_isolated_transcripts(
    runner, monkeypatch, tmp_path, entrypoint, capsys
):
    from flight_baggage_agent.knowledge.retrieval.semantic_index import SemanticIndex

    from PIL import Image

    photo = tmp_path / "attachment.png"
    if entrypoint == "image":
        Image.new("RGB", (4, 4)).save(photo)
        encoded_image = base64.b64encode(photo.read_bytes()).decode("ascii")
        monkeypatch.delenv("LLM_VISION_MODEL", raising=False)
    monkeypatch.setenv("LLM_MODEL", "deepseek/deepseek-v4-flash")
    index = SemanticIndex.load(ROOT / "data", dense=True, questions=True)
    questions = [
        "Hành lý xách tay của tôi có kích thước và cân nặng tối đa là bao nhiêu?",
        "Hành lý xách tay của tôi có được mang thêm một túi xách nhỏ không?",
    ]
    specific = ["Vali 6,2 kg có vượt mức xách tay 7 kg không?",
                "Có tính thêm túi đeo chéo 1,1 kg vào mức xách tay 7 kg không?"]
    vectors = {text: index.vector(key) for key, text in index.vocab.questions.items()
               if text in questions}
    assert set(vectors) == set(questions)
    payloads = []
    encoded = []

    def post(url, **kwargs):
        request = kwargs["json"]
        if url.endswith("/embeddings"):
            text, = request["input"]
            encoded.append(text)
            vector = vectors.get(text)
            if vector is None:  # first test question is not present in the embedding archive
                return httpx.Response(503)
            return httpx.Response(200, json={
                "model": "baai/bge-m3", "data": [{"index": 0, "embedding": vector}],
            })
        payloads.append(request)
        system = request["messages"][0]["content"]
        content = request["messages"][-1]["content"]
        if entrypoint == "image":
            assert request["model"] == "deepseek/deepseek-v4.1-flash"
            user, = (m for m in request["messages"] if m["role"] == "user")
            text, part = user["content"]
            assert part == {"type": "image_url", "image_url": {"url": "data:image/png;base64," + encoded_image}}
            assert text["type"] == "text" and json.dumps(request).count(encoded_image) == 1
            if request["messages"][-1]["role"] == "user":
                content = text["text"]
        data = json.loads(content)
        if "Chọn hướng" in system:
            output = {"route": "research", "focus": "Kiểm tra hai hành động"}
        elif "Cây Ontology kèm số nút" in system:
            assert "xách tay" in system.casefold()
            quotes = ["vé ghi xách tay 7 kg", "túi đeo chéo 1,1 kg thì có được mang cả hai lên không"]
            assert all(quote in data["question"] for quote in quotes)
            output = {"issues": [{"question": q, "quote": quote, "nodes": []}
                                 for q, quote in zip(specific, quotes)]}
        elif "Mỗi vấn đề theo thứ tự" in system:
            output = {"searches": [{"questions": [general, detail]}
                                   for general, detail in zip(questions, specific)]}
        elif "Bạn lọc tài liệu" in system:
            assert request["response_format"] == {"type": "json_object"}
            assert "tools" not in request
            assert len(data["issues"]) == 2
            output = {"keep": {}}
            for i in data["issues"]:
                selected = next(r for r in data["candidates"]
                                if r["ref"].startswith("C") and int(i) in r["issues"])
                output["keep"][i] = [selected["ref"]]
        elif "Dùng read" in system:
            if request["messages"][-1]["role"] == "user":
                assert len(data["issues"]) == 1
                matches = next(iter(data["issues"].values()))["result"]["candidates"]
                assert len(matches) == 1
                names = {tool["function"]["name"] for tool in request["tools"]}
                assert "calculate_baggage" not in names and "read" in names
                assert "research" not in names
                selected = matches[-1]["ref"]
                return httpx.Response(200, json={
                    "choices": [{"finish_reason": "tool_calls", "message": {
                        "role": "assistant", "content": None, "tool_calls": [{
                            "id": "choice", "type": "function", "function": {
                                "name": "read", "arguments": json.dumps({"refs": [selected]}),
                            },
                        }],
                    }}], "usage": {"total_tokens": 50, "cost": 0.001},
                })
            assert data["matches"][0]["text"]
            output = f"Điều kiện áp dụng {data['matches'][0]['citation']}."
        elif "Đối chiếu từng ý" in system:
            assert len(data["issues"]) == 2
            assert all(issue["finding"].startswith("Điều kiện") for issue in data["issues"].values())
            assert data["passages"]
            assert "tools" not in request and "tool_choice" not in request
            assert [m["role"] for m in request["messages"]] == ["system", "user"]
            assert "assessment" not in data and "Dùng read" not in system
            output = "Đã xem " + data["passages"][0]["citation"] + "."
        else:
            pytest.fail("Lượt gọi ngoài luồng nghiên cứu và trả lời")
        return httpx.Response(200, json={
            "choices": [{"finish_reason": "stop", "message": {
                "role": "assistant",
                "content": output if isinstance(output, str) else json.dumps(output),
            }}],
            "usage": {"total_tokens": 50, "cost": 0.001},
        })

    monkeypatch.setattr(httpx, "post", post)
    if entrypoint in ("assistant", "image"):
        from flight_baggage_agent.__main__ import main

        question = (ROOT / "data/eval/domain/independent-baggage-questions-30.txt").read_text(
            encoding="utf-8-sig"
        ).splitlines()[0]
        monkeypatch.delenv("LLM_MODEL")
        monkeypatch.delenv("LLM_PROVIDER")
        options = ["--image", str(photo), "--trace"] if entrypoint == "image" else []
        monkeypatch.setattr(sys, "argv", ["flight-baggage-agent", "--diagnostic", "--text", question, *options])
        main()
        output = capsys.readouterr()
        assert "Đã xem [D" in output.out and "Nguồn đối chiếu" in output.out
        if entrypoint == "image":
            assert "parallel · deepseek/deepseek-v4.1-flash · tối đa 12 lượt" in output.err
            assert encoded_image not in output.err + output.out
            assert str(photo) not in output.err + output.out
        else:
            assert "parallel · deepseek/deepseek-v4-flash · tối đa 12 lượt" in output.err
            assert all(req["reasoning"] == {"effort": "high"} for req in payloads)
        assert "Đánh giá và trả lời" in output.err and "hybrid" in output.err
        assert len(payloads) == 9
        assert encoded == [question, *(v for pair in zip(questions, specific) for v in pair)]
        return
    assert runner("--diagnostic", "--pipeline", "parallel", "--backend", "openrouter", "--limit", "1") == 0
    (folder,) = tmp_path.iterdir()
    (row,) = lines(folder / "results.jsonl")
    assert row["generation_requests"] == len(payloads) == 9
    assert row["tokens"] == 450 and row["reported_cost_usd"] == pytest.approx(0.009)
    assert row["shown_count"] and row["citation_count"] == 1
    assert all(req["reasoning"] == {"effort": "high"} for req in payloads)
    events = lines(folder / row["trace"])
    assert [e["stage"] for e in events if "request" in e] == [
        "conversation", "generalize", "plan", "filter", *["evidence"] * 4, "review_response",
    ]
    assert [e["answer"] for e in events if "answer" in e] == [row["answer"]["text"]]
    assert encoded == [row["question"], *(v for pair in zip(questions, specific) for v in pair)]
    assert len(row["retrievals"]) == len(encoded)
    assert not any(r["query"]["query_id"].startswith("expanded/") for r in row["retrievals"])
    assert "hybrid" in row["modes"]
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["config"]["pipeline"] == "parallel"
    assert manifest["config"]["max_requests"] == 12
    assert manifest["config"]["top_k"] is None
    assert manifest["config"]["search_options"]["thresholds"]["min_cosine"] == 0.6
    assert manifest["config"]["search_options"]["expansions"] == 0
    diagnostic = (folder / row["trace"]).with_name("diagnostic.txt").read_text()
    for expected in ("Lập kế hoạch tra cứu", "lọc ban đầu", "Đánh giá và trả lời", "9 lượt sinh",
                     "Ứng viên", "chọn · C", row["answer"]["text"], "hybrid"):
        assert expected in diagnostic
    assert "router-test-secret" not in diagnostic and "reasoning_details" not in diagnostic
