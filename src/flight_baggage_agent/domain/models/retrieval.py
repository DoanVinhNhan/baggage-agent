"""A search plan contains one or more focused queries per evidence need."""

from datetime import date
from typing import Literal, Self

from pydantic import Field, model_validator

from .base import DomainModel, Target, Text, unique_ids
from .input import NormalizedInput
from .intent import BaggageType
from .trip import CarrierCode, CountryCode

DocumentCategory = Literal[
    "international_regulation", "national_law_security", "airline_policy", "airport_customs"
]


class SearchQuery(DomainModel):
    query_id: Text
    reliable_aliases_only: bool = False
    level: Literal["auto", "document", "section", "chunk"] = "chunk"
    query_text: Text
    baggage_type: BaggageType | None
    carrier: CarrierCode | None = None
    country: CountryCode | None = None
    flight_date: date | None = None
    doc_categories: tuple[DocumentCategory, ...] = (
        "international_regulation",
        "national_law_security",
        "airline_policy",
        "airport_customs",
    )
    top_k: int = Field(default=5, ge=1, le=50, strict=True)

    def accepts_baggage(self, scope: str) -> bool:
        return scope == "both" or (
            scope in ("cabin", "checked") and self.baggage_type in (None, scope)
        )

    @model_validator(mode="after")
    def validate_filters(self) -> Self:
        if not self.doc_categories:
            raise ValueError("at least one document category is required")
        unique_ids(self.doc_categories, "doc_category")
        return self


class EvidenceNeed(Target):
    need_id: Text
    purpose: Text
    queries: tuple[SearchQuery, ...] = Field(min_length=1)
    broader_query: SearchQuery | None = None

    @property
    def all_queries(self) -> tuple[SearchQuery, ...]:
        return self.queries + (self.broader_query,) if self.broader_query else self.queries


class RetrievalPlan(DomainModel):
    normalized_input: NormalizedInput
    needs: tuple[EvidenceNeed, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def check_links(self) -> Self:
        context = self.normalized_input
        unique_ids(tuple(n.need_id for n in self.needs), "need_id")
        unique_ids(tuple(q.query_id for n in self.needs for q in n.all_queries), "query_id")
        for need in self.needs:
            need.check_target(context.item_ids, context.baggage_ids, context.segment_ids)
            for query in need.all_queries:
                if query.baggage_type is None or (
                    context.intent and query.baggage_type != context.intent.baggage_type
                ):
                    raise ValueError("search scope conflicts with intent")
            if need.broader_query:
                excluded = {"query_id", "query_text"}
                filters = need.queries[0].model_dump(exclude=excluded)
                if need.broader_query.model_dump(exclude=excluded) != filters:
                    raise ValueError("broader query cannot change search filters")
        return self
