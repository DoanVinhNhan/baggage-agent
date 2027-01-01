"""Boundary to a ranked document search. Scores are not decision confidence."""

from typing import Protocol

from pydantic import Field

from flight_baggage_agent.domain.models.base import DomainModel
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.retrieval import SearchQuery


class GuideMatch(DomainModel):
    """Navigation only. The anchor carries scope and is never delivered as a passage."""

    anchor: Evidence
    section_id: str | None = None
    title: str
    summary: str = ""
    page_start: int
    page_end: int


class SearchResponse(DomainModel):
    hits: tuple[Evidence, ...]
    guides: tuple[GuideMatch, ...] = ()
    retrieval_mode: str
    rerank_model: str | None = None
    rerank_error: str | None = None
    rerank_cost_usd: float | None = None
    navigation: dict[str, dict[str, str]] = Field(default_factory=dict)
    fallback_reason: str | None = None
    freshness_warning: str | None = None
    conflict_warning: str | None = None
    filtered_outdated_sources: tuple[str, ...] = ()


class Retriever(Protocol):
    def search(self, query: SearchQuery) -> SearchResponse: ...


class CandidateThresholds(DomainModel):
    """Independent gates for discovery, before any ranking or top-k cutoff."""

    min_cosine: float = Field(default=0.60, gt=0, le=1)
    min_bm25: float = Field(default=0.46, gt=0, le=1)


class SearchOptions(DomainModel):
    """Backend policy, never part of the model's tool schema."""

    thresholds: CandidateThresholds | None = None
    original: bool = False
    ontology: bool = False
    doc2query: bool = False
    suggestions: bool = False
    nodes_per_axis: int = Field(default=3, ge=1, le=10)
    expansions: int = Field(default=3, ge=0, le=8)
    hints: int = Field(default=3, ge=0, le=8)

    @classmethod
    def profile(cls, name, **overrides):
        level = ("baseline", "v1", "v2", "v3", "v4").index(name)
        flags = ("original", "ontology", "doc2query", "suggestions")
        return cls(**{**{key: i < level for i, key in enumerate(flags)}, **overrides})

    @property
    def semantic(self):
        return self.ontology or self.doc2query


class ResearchBatch(DomainModel):
    results: tuple[tuple[SearchQuery, SearchResponse], ...]
    concepts: tuple[str, ...] = ()
    questions: tuple[str, ...] = ()
    semantic_mode: str = ""
