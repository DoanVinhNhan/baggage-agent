"""Traceable excerpts, independent of the backend's ranking scores."""

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import AnyHttpUrl, Field, StrictBool, model_validator

from .base import DomainModel, RawText, Text
from .intent import BaggageType

VerificationStatus = Literal["unverified", "preliminary", "verified", "synthetic_test_fixture"]
EffectiveStatus = Literal[
    "active",
    "expired",
    "superseded",
    "draft",
    "issued_not_effective",
    "partially_repealed",
    "suspended",
]


class SourceReference(DomainModel):
    source_id: Text
    title: Text
    publisher: Text
    version: Text
    locator: Text
    url: AnyHttpUrl | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    effective_status: EffectiveStatus
    verification_status: VerificationStatus
    authority_tier: Annotated[int, Field(ge=1, le=5, strict=True)]

    @model_validator(mode="after")
    def check_dates(self) -> Self:
        if self.effective_from and self.effective_to and self.effective_from > self.effective_to:
            raise ValueError("reversed effective dates")
        return self


class Evidence(SourceReference):
    evidence_id: Text
    chunk_id: Text
    excerpt: RawText
    baggage_scope: BaggageType | Literal["both", "not_applicable"]
    # Only the trusted catalog adapter can opt a retrieved excerpt into cloud analysis.
    public_for_llm: StrictBool = False
    review_overdue: StrictBool = False
    carriers: tuple[Text, ...] = ()
    countries: tuple[Text, ...] = ()
    airports: tuple[Text, ...] = ()
    route_types: tuple[Text, ...] = ()
    need_id: Text | None = None
    segment_id: Text | None = None
