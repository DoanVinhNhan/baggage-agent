"""Exercise the real adapter and retriever without a Gemini account or network."""

import json
from pathlib import Path
from unittest.mock import Mock

import httpx
import numpy as np
import pytest

from flight_baggage_agent.application.orchestrators.retrieval_executor import execute_plan
from flight_baggage_agent.application.orchestrators.retrieval_planner import RetrievalPlanner
from flight_baggage_agent.application.queries.retrieval_terms import CATEGORY_TERMS, TOPICS
from flight_baggage_agent.domain.models.input import AgentInput, NormalizedInput
from flight_baggage_agent.interfaces.cli.input_normalizer import (
    build_normalizer,
    build_query_generator,
)
from flight_baggage_agent.knowledge.metadata.schema import DocumentChunk, SourceCatalog
from flight_baggage_agent.knowledge.retrieval.adapter import KnowledgeRetrievalAdapter
from flight_baggage_agent.knowledge.retrieval.query_encoder import GeminiQueryEncoder
from flight_baggage_agent.knowledge.retrieval.retriever import KnowledgeRetriever
from flight_baggage_agent.knowledge.retrieval.vector_index import VectorIndex

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests/fixtures"
ONTOLOGY = ROOT / "data/processed/ontology/ontology_v0.json"


def test_known_vocabulary_covers_versioned_categories():
    categories = json.loads(ONTOLOGY.read_text(encoding="utf-8"))["categories"]
    assert set(CATEGORY_TERMS) == set(TOPICS) == {c["category_id"] for c in categories}


def test_real_index_finds_vietjet_fish_sauce_clause_and_keeps_citations():
    context = NormalizedInput.model_validate_json(
        (FIXTURES / "retrieval/fish_sauce.json").read_bytes()
    )
    retriever = KnowledgeRetriever.from_paths(
        catalog_path=ROOT / "data/raw/catalog.json",
        chunks_path=ROOT / "data/processed/chunks.jsonl",
        bm25_path=ROOT / "data/indexes/bm25_v0.json",
        ontology_path=ONTOLOGY,
    )
    plan = RetrievalPlanner().plan(context)
    result = execute_plan(plan, KnowledgeRetrievalAdapter(retriever))
    odour = next(n for n in plan.needs if n.purpose == "odour")
    top = result.evidence_for(odour.need_id)[0]
    assert top.segment_id == odour.segment_id == "domestic"
    assert top.need_id == odour.need_id
    assert top.source_id == "vj-conditions-of-carriage"
    assert "fish sauce" in top.excerpt.casefold()
    assert "16" in top.locator
    assert top.chunk_id in retriever.chunks_by_id
    assert top.excerpt == retriever.chunks_by_id[top.chunk_id].text
    assert top.title == retriever.docs_by_id[top.source_id].title
    assert all(t.retrieval_mode == "bm25_only" for t in result.traces)
    assert len(result.evidence) == len({e.chunk_id for e in result.evidence})
    assert len(result.evidence) < sum(len(t.evidence_ids) for t in result.traces)


def synthetic_adapter(encoder=None):
    raw = json.loads(
        (FIXTURES / "knowledge/synthetic_policy_corpus.json").read_text(encoding="utf-8")
    )
    catalog = SourceCatalog.model_validate(raw["catalog"])
    chunks = [DocumentChunk.model_validate(chunk) for chunk in raw["chunks"]]
    vector = None
    if encoder is not None:
        vector = VectorIndex(
            chunk_ids=[chunk.chunk_id for chunk in chunks],
            vectors=np.ones((len(chunks), 2)),
            manifest={"model_name": encoder.model_name},
        )
    return KnowledgeRetrievalAdapter(
        KnowledgeRetriever(
            catalog=catalog,
            chunks=chunks,
            vector_index=vector,
            query_encoder=encoder,
        )
    )


def battery_plan(intent, carrier="VJ"):
    context = NormalizedInput(
        original_input={
            "conversation_id": "private-id",
            "raw_text": "Tôi bay vé XYZ123. Có mang được không?",
        },
        intent=intent,
        items=[
            {
                "item_id": "battery",
                "raw_name": "unconfirmed text",
                "normalized_name": "pin dự phòng",
                "classifications": [
                    {
                        "category_id": "power_bank_spare_battery",
                        "subtype_id": "power_bank",
                        "method": "fixture",
                        "confidence": 1,
                        "source": "fixture",
                    }
                ],
            }
        ],
        trip={
            "segments": [
                {
                    "segment_id": "first",
                    "origin": {"country": "VN"},
                    "operating_carrier": carrier,
                    "departure_date": "2026-12-20",
                }
            ]
        },
    )
    return RetrievalPlanner().plan(context)


@pytest.mark.parametrize(
    ("intent", "carrier", "expected"),
    [
        ("check_cabin_item", "VN", {"syn-cabin-pb-01", "syn-vna-cabin-01"}),
        ("check_cabin_item", "VJ", {"syn-cabin-pb-01", "syn-vj-cabin-01"}),
        ("check_cabin_item", None, {"syn-cabin-pb-01", "syn-vna-cabin-01", "syn-vj-cabin-01"}),
        ("check_checked_item", "VJ", {"syn-checked-pb-01"}),
    ],
)
def test_backend_filters_and_no_cross_baggage_leakage(intent, carrier, expected):
    plan = battery_plan(intent, carrier)
    result = execute_plan(plan, synthetic_adapter())
    assert {e.chunk_id for e in result.evidence} == expected
    if carrier:
        assert not result.unscoped_policy_need_ids
        assert any("syn-expired-2019" in t.filtered_outdated_sources for t in result.traces)
    else:
        policy = next(n for n in plan.needs if n.purpose == "airline_policy")
        assert result.unscoped_policy_need_ids == (policy.need_id,)
        for need in plan.needs:
            if need != policy:
                assert {e.chunk_id for e in result.evidence_for(need.need_id)} == {
                    "syn-cabin-pb-01"
                }
    if intent == "check_checked_item":
        policy = next(n for n in plan.needs if n.purpose == "airline_policy")
        assert result.empty_need_ids == (policy.need_id,)


@pytest.mark.parametrize(
    ("http_status", "mode"),
    [
        (200, "hybrid"),
        (401, "bm25_fallback"),
        (403, "bm25_fallback"),
        (429, "bm25_fallback"),
    ],
)
def test_gemini_encoder_receives_only_planned_text_and_fallback_is_visible(http_status, mode):
    sent = []

    def post(url, headers, payload, timeout):
        sent.append(payload["content"]["parts"][0]["text"])
        return httpx.Response(http_status, json={"embedding": {"values": [1, 0]}})

    encoder = GeminiQueryEncoder(api_key="offline-test", dimension=2, http_post=post)
    plan = battery_plan("check_cabin_item")
    result = execute_plan(plan, synthetic_adapter(encoder))
    assert sent == [q.query_text for n in plan.needs for q in n.queries]
    assert all("power bank" in t and "XYZ123" not in t and "unconfirmed" not in t for t in sent)
    assert all(t.retrieval_mode == mode for t in result.traces)
    reason = None if http_status == 200 else "query_encoder_unavailable"
    assert all(t.fallback_reason == reason for t in result.traces)
    assert {e.chunk_id for e in result.evidence} == {"syn-cabin-pb-01", "syn-vj-cabin-01"}


def replay_query_models(case):
    first = dict(case["output"])
    second = {"search_needs": first.pop("search_needs")}
    reader, writer = Mock(), Mock()
    reader.generate.return_value = json.dumps(first, ensure_ascii=False)
    writer.generate.return_value = json.dumps(second, ensure_ascii=False)
    plan = RetrievalPlanner().plan_turn(
        AgentInput(conversation_id="replay", raw_text=case["text"]),
        build_normalizer(ONTOLOGY, model=reader),
        build_query_generator(model=writer),
    )
    reader.generate.assert_called_once()
    writer.generate.assert_called_once()
    return plan


def test_replay_query_skill_against_real_bm25_without_assuming_airline():
    case = json.loads((FIXTURES / "retrieval/fish_sauce_queries.json").read_text(encoding="utf-8"))
    plan = replay_query_models(case)
    assert [i.normalized_name for i in plan.normalized_input.items] == ["nước mắm"]
    assert all("kéo" not in q.query_text for n in plan.needs for q in n.queries)
    retriever = KnowledgeRetriever.from_paths(
        catalog_path=ROOT / "data/raw/catalog.json",
        chunks_path=ROOT / "data/processed/chunks.jsonl",
        bm25_path=ROOT / "data/indexes/bm25_v0.json",
        ontology_path=ONTOLOGY,
    )
    result = execute_plan(plan, KnowledgeRetrievalAdapter(retriever))
    (policy,) = result.unscoped_policy_need_ids
    assert all(q.carrier is None for n in plan.needs for q in n.all_queries)
    assert any(
        hit.source_id == "vj-conditions-of-carriage"
        and "16" in hit.locator
        and "fish sauce" in hit.excerpt.casefold()
        for hit in result.evidence_for(policy)
    )


def test_query_skill_sends_only_distinct_separate_phrases_to_encoder():
    case = json.loads((FIXTURES / "retrieval/fish_sauce_queries.json").read_text(encoding="utf-8"))
    plan = replay_query_models(case)
    sent = []

    def post(url, headers, payload, timeout):
        sent.append(payload["content"]["parts"][0]["text"])
        return httpx.Response(200, json={"embedding": {"values": [1, 0]}})

    encoder = GeminiQueryEncoder(api_key="offline-test", dimension=2, http_post=post)
    execute_plan(plan, synthetic_adapter(encoder))
    expected = [row[lang] for row in case["output"]["search_needs"] for lang in ("vi", "en")]
    assert sent == expected
    assert case["text"] not in sent
