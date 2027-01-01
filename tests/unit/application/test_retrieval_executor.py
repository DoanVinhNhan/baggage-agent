"""Deduplication and provenance tests. No data index is needed here."""

from unittest.mock import Mock

import pytest

from flight_baggage_agent.application.orchestrators.retrieval_executor import execute_plan
from flight_baggage_agent.application.orchestrators.retrieval_planner import RetrievalPlanner
from flight_baggage_agent.application.ports.retriever import SearchResponse
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.input import NormalizedInput
from flight_baggage_agent.domain.models.retrieval import RetrievalPlan

ORIGINAL = dict(conversation_id="test", raw_text="một câu hỏi")


def excerpt(key, **kwargs):
    return Evidence(
        evidence_id=key,
        chunk_id=key,
        source_id="same-doc",
        title="Test",
        publisher="test publisher",
        version="1",
        locator="p. 5",
        authority_tier=2,
        effective_status="active",
        verification_status="synthetic_test_fixture",
        excerpt=f"Text for {key}",
        baggage_scope="both",
        **kwargs,
    )


def test_identical_searches_are_shared_but_not_their_targets():
    plan = RetrievalPlanner().plan(
        NormalizedInput(
            original_input=ORIGINAL,
            intent="check_cabin_item",
            items=[dict(item_id=i, raw_name="x", normalized_name="máy tính") for i in ("a", "b")],
        )
    )
    retriever = Mock()
    retriever.search.return_value = SearchResponse(
        hits=(excerpt("1"), excerpt("1")),
        retrieval_mode="bm25_only",
    )
    result = execute_plan(plan, retriever)
    # One general and one airline lookup cover both items.
    assert retriever.search.call_count == 2
    assert len(result.evidence) == 1
    assert [n.item_id for n in plan.needs] == ["a", "a", "b", "b"]
    assert len(result.traces) == 4
    for need in plan.needs:
        matches = result.evidence_for(need.need_id)
        assert len(matches) == 1 and matches[0].need_id == need.need_id
        assert matches[0].chunk_id == result.evidence[0].chunk_id
    assert {t.query_id for t in result.traces} == {n.queries[0].query_id for n in plan.needs}
    execute_plan(plan, retriever)
    assert retriever.search.call_count == 4  # no cross-request cache


def test_scope_date_and_limit_are_part_of_search_identity():
    context = NormalizedInput(
        original_input=ORIGINAL,
        intent="check_checked_item",
        items=[dict(item_id="a", raw_name="x", normalized_name="x")],
    )
    base = RetrievalPlanner().plan(context).needs[0]
    query = base.queries[0]
    variants = [
        query.model_copy(update={"query_id": f"v{i}", **changes})
        for i, changes in enumerate(
            (
                {"country": "JP"},
                {"carrier": "VN"},
                {"top_k": 1},
                {"doc_categories": ("airport_customs",)},
            )
        )
    ]
    dated = type(query).model_validate(
        dict(query.model_dump(), query_id="d", flight_date="2026-09-03")
    )
    queries = (query, *variants, dated)
    plan = RetrievalPlan(
        normalized_input=context, needs=(base.model_copy(update={"queries": queries}),)
    )
    retriever = Mock()
    retriever.search.return_value = SearchResponse(hits=(), retrieval_mode="bm25_only")
    result = execute_plan(plan, retriever)
    assert retriever.search.call_count == len(queries)
    assert result.empty_need_ids == (base.need_id,)
    assert len(result.traces) == len(queries)


def test_shared_source_keeps_separate_segments_and_targets():
    plan = RetrievalPlanner().plan(
        NormalizedInput(
            original_input=ORIGINAL,
            intent="check_checked_item",
            items=[dict(item_id="a", raw_name="x", normalized_name="x")],
            trip={"segments": [{"segment_id": "out"}, {"segment_id": "back"}]},
        )
    )
    retriever = Mock()
    retriever.search.return_value = SearchResponse(hits=(excerpt("x"),), retrieval_mode="bm25_only")
    result = execute_plan(plan, retriever)
    assert len(result.evidence) == 1 and result.evidence[0].segment_id is None
    for need in plan.needs:
        (hit,) = result.evidence_for(need.need_id)
        assert hit.segment_id == need.segment_id and hit.need_id == need.need_id
    with pytest.raises(KeyError):
        result.evidence_for("missing")


def test_dedup_uses_chunk_identity_preserves_ranking_and_diagnostics():
    plan = RetrievalPlanner().plan(
        NormalizedInput(
            original_input=ORIGINAL,
            intent="check_checked_baggage",
            items=[dict(item_id="unknown", raw_name="đàn guitar")],
        )
    )
    first, second = plan.needs
    one, two = excerpt("a", need_id=first.need_id), excerpt("b")
    other = one.model_copy(update={"evidence_id": "new-id", "need_id": second.need_id})
    retriever = Mock()
    retriever.search.side_effect = [
        SearchResponse(hits=(one, two), retrieval_mode="hybrid"),
        SearchResponse(
            hits=(two, other),
            retrieval_mode="bm25_fallback",
            fallback_reason="encoder",
            conflict_warning="multiple tiers",
            freshness_warning="review",
            filtered_outdated_sources=("expired",),
        ),
    ]
    result = execute_plan(plan, retriever)
    assert result.unplanned_item_ids == ("unknown",)
    assert result.empty_need_ids == ()
    assert [e.chunk_id for e in result.evidence] == ["a", "b"]
    assert all(e.need_id is None for e in result.evidence)
    assert [e.chunk_id for e in result.evidence_for(second.need_id)] == ["b", "a"]
    assert result.traces[1].fallback_reason == "encoder"
    assert result.traces[1].filtered_outdated_sources == ("expired",)
    assert result.traces[1].freshness_warning == "review"
    assert result.traces[1].conflict_warning == "multiple tiers"


def test_no_hits_differs_from_unresolved_items():
    plan = RetrievalPlanner().plan(
        NormalizedInput(
            original_input=ORIGINAL,
            intent="check_checked_baggage",
            items=[
                dict(item_id="a", raw_name="món A"),
                dict(item_id="b", raw_name="B", normalized_name="B"),
            ],
        )
    )
    retriever = Mock()
    retriever.search.side_effect = [
        SearchResponse(hits=(), retrieval_mode="bm25_only"),
        SearchResponse(hits=(excerpt("b"),), retrieval_mode="bm25_only"),
        SearchResponse(hits=(excerpt("a"),), retrieval_mode="bm25_only"),
        SearchResponse(hits=(), retrieval_mode="bm25_only"),
    ]
    result = execute_plan(plan, retriever)
    assert result.unplanned_item_ids == ("a",)
    assert result.empty_need_ids == (plan.needs[0].need_id, plan.needs[3].need_id)
    assert result.evidence_for(plan.needs[0].need_id) == ()


@pytest.mark.parametrize(
    ("update", "message"),
    [
        ({"baggage_scope": "checked"}, "scope"),
        ({"segment_id": "unrelated"}, "segment"),
        ({"excerpt": "different content"}, "inconsistent chunk"),
        ({"chunk_id": "another chunk"}, "inconsistent evidence"),
    ],
)
def test_invalid_backend_hits_are_rejected(update, message):
    plan = RetrievalPlanner().plan(
        NormalizedInput(original_input=ORIGINAL, intent="check_cabin_baggage")
    )
    hit = excerpt("a")
    retriever = Mock()
    retriever.search.return_value = SearchResponse(
        hits=(hit, hit.model_copy(update=update)),
        retrieval_mode="bm25_only",
    )
    with pytest.raises(ValueError, match=message):
        execute_plan(plan, retriever)
