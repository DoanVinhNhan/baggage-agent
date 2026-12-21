"""Cross-module compatibility belongs outside the pure domain unit tests."""

import pytest

from flight_baggage_agent.domain.models.retrieval import SearchQuery
from flight_baggage_agent.knowledge.retrieval.retriever import RetrievalQuery


@pytest.mark.parametrize("kind", ["checked", "cabin"])
def test_search_filters_match_retriever(kind):
    query = SearchQuery(
        query_id="q",
        query_text="fish sauce packaging",
        baggage_type=kind,
        carrier="VJ",
        country="VN",
        flight_date="2026-12-20",
    )
    payload = query.model_dump(mode="json", exclude={"query_id"})
    parsed = RetrievalQuery.model_validate(payload).model_dump(mode="json")
    assert {k: parsed[k] for k in payload} == payload
    assert parsed["include_inactive"] is False
