"""Boundary to a ranked document search. Scores are not decision confidence."""

from typing import Protocol

from flight_baggage_agent.domain.models.base import DomainModel
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.retrieval import SearchQuery


class SearchResponse(DomainModel):
    hits: tuple[Evidence, ...]
    retrieval_mode: str
    fallback_reason: str | None = None
    freshness_warning: str | None = None
    conflict_warning: str | None = None
    filtered_outdated_sources: tuple[str, ...] = ()


class Retriever(Protocol):
    def search(self, query: SearchQuery) -> SearchResponse: ...
