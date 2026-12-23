"""Run the actual CLI, local indexes and adapters. Replace only external HTTP."""

import json
import runpy
import sys
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from flight_baggage_agent.interfaces.cli.answer import build_answer_generator

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts/dev/inspect_retrieval.py"
FIXTURES = ROOT / "tests/fixtures/retrieval"
QUESTION = "Bắp rang có được xách tay lên máy bay không?"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "offline-test")
    for name in ["INPUT", "QUERY", "ANSWER"]:
        monkeypatch.delenv("GEMINI_" + name + "_MODEL", raising=False)
    monkeypatch.setattr(httpx.Client, "send", Mock(side_effect=AssertionError("offline")))


def run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), *map(str, args)])
    runpy.run_path(str(SCRIPT), run_name="__main__")


def provider_reply(body):
    return httpx.Response(
        200,
        json={
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {"parts": [{"text": json.dumps(body, ensure_ascii=False)}]},
                }
            ]
        },
    )


def draft(*rows):
    return {"findings": rows, "question": "", "missing_field": "", "question_need_id": ""}


def test_real_catalog_and_saved_queries_call_only_answer_model(monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_ANSWER_MODEL", "writer-specific")

    def post(url, **kwargs):
        assert url.endswith("/writer-specific:generateContent")
        body = kwargs["json"]
        assert "answer-baggage-question" in str(body["systemInstruction"])
        assert "classify-baggage-items" not in str(body)
        assert "plan-baggage-queries" not in str(body)
        context = json.loads(body["contents"][0]["parts"][0]["text"])
        assert context["facts"]["baggage_type"] == "checked"
        assert "raw_text" not in context["facts"]
        assert not any(n["decisive_refs"] for n in context["needs"])
        for n in context["needs"]:
            for ref in n["refs"]:
                chunk = context["chunks"][ref]
                if chunk["publisher"] == "Vietjet Air" and "fish sauce" in chunk["text"].lower():
                    text = " ".join(chunk["text"].split())
                    start = text.lower().index("fish sauce")
                    return provider_reply(
                        draft(
                            {
                                "need_id": n["need_id"],
                                "ref": ref,
                                "quote": text[start : start + len("fish sauce")],
                                "check": "general",
                                "status": "reference",
                                "explanation": "Điều lệ Vietjet Air nhắc đến nước mắm. Cần xem đủ điều khoản để xác nhận.",
                            }
                        )
                    )
        pytest.fail("Expected the real Vietjet passage in model input")

    request = Mock(side_effect=post)
    monkeypatch.setattr(httpx, "post", request)
    run(
        monkeypatch,
        "--answer",
        "--backend",
        "bm25",
        "--replay",
        FIXTURES / "fish_sauce_queries.json",
    )
    out = capsys.readouterr().out
    assert "Chưa thể kết luận" in out and "nước mắm" in out
    assert "Trang 16" in out and "vietjetair.com" in out and "[1]" in out
    assert "Truy vấn từ phản hồi" not in out and "offline-test" not in out
    request.assert_called_once()


@pytest.mark.parametrize("ok", [True, False])
def test_end_to_end_distinct_models_and_hybrid_retrieval(monkeypatch, capsys, ok):
    first = json.loads((FIXTURES / "popcorn_input.json").read_text())
    second = {
        "search_needs": [
            {
                "purpose": "carriage",
                "item_id": "item-1",
                "vi": "Bắp rang hành lý xách tay",
                "en": "Popcorn in cabin baggage",
            }
        ]
    }
    sent = []

    def post(url, **kwargs):
        body = kwargs["json"]
        sent.append(url.split("/")[-1])
        if url.endswith(":embedContent"):
            assert body["content"]["parts"][0]["text"] in (
                "Bắp rang hành lý xách tay",
                "Popcorn in cabin baggage",
            )
            if not ok:
                return httpx.Response(503)
            return httpx.Response(200, json={"embedding": {"values": [1.0] + [0.0] * 767}})
        prompt = body["systemInstruction"]["parts"][0]["text"]
        facts = json.loads(body["contents"][0]["parts"][0]["text"])
        if url.endswith("/gemini-4-hydrogen:generateContent"):
            assert "classify-baggage-items" in prompt and "answer-baggage-question" not in prompt
            assert facts["raw_text"] == QUESTION
            return provider_reply(first)
        if url.endswith("/gemini-3.5-flash-lite:generateContent"):
            assert "plan-baggage-queries" in prompt and "answer-baggage-question" not in prompt
            assert "chunks" not in facts
            return provider_reply(second)
        assert url.endswith("/gemini-3.8-flash:generateContent")
        assert len(facts["chunks"]) > 0 and "answer-baggage-question" in prompt
        assert facts["facts"]["items"][0]["normalized_name"] == "bắp rang"
        assert QUESTION not in str(facts)
        assert "raw_text" not in str(facts)
        assert not any(n["decisive_refs"] for n in facts["needs"])
        policy = next(n for n in facts["needs"] if n["purpose"] == "airline_policy")
        answer = draft()
        answer.update(
            question="Bạn bay hãng nào?",
            question_need_id=policy["need_id"],
            missing_field="operating_carrier",
        )
        return provider_reply(answer)

    monkeypatch.setattr(httpx, "post", post)
    run(monkeypatch, "--legacy", "--answer", "--text", QUESTION, "--top-k", "2")
    captured = capsys.readouterr()
    assert "Bạn bay hãng nào?" in captured.out
    assert "Truy vấn do LLM" not in captured.out and "offline-test" not in captured.out
    assert ("BM25" in captured.err) == (not ok)
    assert [s for s in sent if s.endswith("generateContent")] == [
        "gemini-4-hydrogen:generateContent",
        "gemini-3.5-flash-lite:generateContent",
        "gemini-3.8-flash:generateContent",
    ]
    assert sent[-1].startswith("gemini-3.8") and any(s.endswith("embedContent") for s in sent)


def test_ambiguous_input_stops_at_first_request(monkeypatch, capsys):
    first = json.loads((FIXTURES / "popcorn_input.json").read_text())
    first.update(intent=None, unresolved_mentions=["lên máy bay"])
    post = Mock(return_value=provider_reply(first))
    monkeypatch.setattr(httpx, "post", post)
    run(monkeypatch, "--legacy", "--text", "Bắp rang lên máy bay được không?", "--answer", "--backend", "bm25")
    assert "xách tay hay ký gửi?" in capsys.readouterr().out
    post.assert_called_once()


def test_answer_model_404_and_no_plan_only_generation(monkeypatch, capsys):
    post = Mock(return_value=httpx.Response(404, text="offline-test"))
    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(SystemExit):
        run(monkeypatch, "--answer", "--backend", "plan", "--text", QUESTION)
    post.assert_not_called()
    with pytest.raises(SystemExit) as failed:
        run(monkeypatch, "--answer", "--backend", "bm25", FIXTURES / "fish_sauce.json")
    assert failed.value.code == 1
    captured = capsys.readouterr()
    assert "GEMINI_ANSWER_MODEL" in captured.err and "offline-test" not in captured.err
    post.assert_called_once()


def test_default_answer_model_independent_of_others(monkeypatch):
    monkeypatch.setenv("GEMINI_INPUT_MODEL", "other-input")
    monkeypatch.setenv("GEMINI_QUERY_MODEL", "other-query")
    assert build_answer_generator().model.model == "gemini-3.8-flash"


@pytest.mark.parametrize("rights", ["restricted", "licensed", "internal_non_secret"])
def test_adapter_never_sends_non_public_documents(rights):
    from flight_baggage_agent.knowledge.metadata.schema import UsageRights
    from flight_baggage_agent.knowledge.retrieval.adapter import _evidence
    from flight_baggage_agent.knowledge.retrieval.retriever import (
        KnowledgeRetriever,
        RetrievalQuery,
    )

    data = ROOT / "data"
    retriever = KnowledgeRetriever.from_paths(
        catalog_path=data / "raw/catalog.json",
        chunks_path=data / "processed/chunks.jsonl",
        bm25_path=data / "indexes/bm25_v0.json",
    )
    hit = retriever.retrieve(
        RetrievalQuery(query_text="fish sauce", baggage_type="checked", top_k=1)
    ).hits[0]
    doc = hit.document.model_copy(update={"usage_rights": UsageRights(rights)})
    assert not _evidence(hit.model_copy(update={"document": doc})).public_for_llm
