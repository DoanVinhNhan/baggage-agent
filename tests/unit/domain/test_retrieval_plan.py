import pytest
from pydantic import ValidationError

from flight_baggage_agent.domain.models.retrieval import (
    EvidenceNeed,
    RetrievalPlan,
    SearchQuery,
)

CONTEXT = {
    "original_input": {"conversation_id": "s", "raw_text": "Ký gửi nước mắm và dầu gội"},
    "intent": "check_checked_baggage",
    "items": [{"item_id": "f", "raw_name": "nước mắm"}, {"item_id": "s", "raw_name": "dầu gội"}],
    "baggage": {"pieces": [{"baggage_id": "b", "item_ids": ["f", "s"]}]},
}
QUERY = dict(query_id="q1", query_text="Thực phẩm có mùi ký gửi", baggage_type="checked")
NEED = dict(need_id="n1", purpose="Đóng gói", item_id="f", queries=[QUERY])


def test_multiple_searches_grouped_by_item_and_allowance():
    english = SearchQuery(
        **(
            QUERY
            | {
                "query_id": "q2",
                "query_text": "fish sauce packaging",
                "country": "VN",
                "carrier": "VJ",
                "flight_date": "2026-01-10",
            }
        )
    )
    other = SearchQuery(query_id="q3", query_text="dầu gội ký gửi", baggage_type="checked")
    allowance = SearchQuery(query_id="q4", query_text="hạn mức ký gửi", baggage_type="checked")
    plan = RetrievalPlan(
        normalized_input=CONTEXT,
        needs=(
            EvidenceNeed(**(NEED | {"queries": [QUERY, english]})),
            EvidenceNeed(need_id="n2", purpose="Chất lỏng", item_id="s", queries=(other,)),
            EvidenceNeed(need_id="n3", purpose="Hạn mức", baggage_id="b", queries=(allowance,)),
        ),
    )
    assert plan.needs[0].queries[1].carrier == "VJ"
    assert plan.needs[1].item_id == "s"
    assert RetrievalPlan.model_validate_json(plan.model_dump_json()) == plan


@pytest.mark.parametrize(
    "changes",
    [
        {"baggage_type": "both"},
        {"top_k": 0},
        {"top_k": 51},
        {"query_text": "  "},
        {"doc_categories": ["project_specification"]},
        {"doc_categories": []},
    ],
)
def test_invalid_query_filters(changes):
    with pytest.raises(ValidationError):
        SearchQuery(**(QUERY | changes))


@pytest.mark.parametrize(
    "changes",
    [
        {"item_id": "ghost"},
        {"segment_id": "ghost"},
        {"baggage_id": "b"},
        {"item_id": None, "baggage_id": "ghost"},
        {"queries": []},
        {"queries": [QUERY | {"baggage_type": "cabin"}]},
        {"queries": [QUERY, QUERY]},
    ],
)
def test_invalid_search_links(changes):
    with pytest.raises(ValidationError):
        RetrievalPlan(normalized_input=CONTEXT, needs=[NEED | changes])


def test_needs_are_unique():
    with pytest.raises(ValidationError, match="duplicate need_id"):
        RetrievalPlan(normalized_input=CONTEXT, needs=[NEED, NEED])
