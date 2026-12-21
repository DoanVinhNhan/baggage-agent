"""Declarative, serializable conditions. No executable expressions."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, StrictInt, model_validator

from ..decisions.status import DecisionStatus
from ..models.base import DomainModel, Text, unique_ids
from ..models.intent import BaggageType
from ..models.trip import AirportCode, CarrierCode, CountryCode, RouteType


class RuleScope(DomainModel):
    baggage_type: BaggageType
    carriers: tuple[CarrierCode, ...] = ()
    countries: tuple[CountryCode, ...] = ()
    airports: tuple[AirportCode, ...] = ()
    route_types: tuple[RouteType, ...] = ()
    effective_from: date | None = None
    effective_to: date | None = None

    @model_validator(mode="after")
    def check_dates(self) -> Self:
        if self.effective_from and self.effective_to and self.effective_from > self.effective_to:
            raise ValueError("reversed effective dates")
        return self


class Exists(DomainModel):
    operator: Literal["exists"]
    attribute: Text


class Comparison(DomainModel):
    operator: Literal["gt", "gte", "lt", "lte"]
    attribute: Text
    value: Decimal
    unit: Text | None = None


class Equality(DomainModel):
    operator: Literal["eq", "neq"]
    attribute: Text
    value: Text | StrictBool | StrictInt
    unit: Text | None = None


class Membership(DomainModel):
    operator: Literal["in"]
    attribute: Text
    values: tuple[Text | StrictInt, ...] = Field(min_length=1)


class Group(DomainModel):
    operator: Literal["all", "any"]
    conditions: tuple[RuleCondition, ...] = Field(min_length=1)


RuleCondition = Annotated[
    Exists | Comparison | Equality | Membership | Group,
    Field(discriminator="operator"),
]
Group.model_rebuild()


class Rule(DomainModel):
    rule_id: Text
    version: Text
    category_id: Text | None = None
    subtype_id: Text | None = None
    scope: RuleScope
    condition: RuleCondition
    exceptions: tuple[RuleCondition, ...] = ()
    decision: DecisionStatus
    required_attributes: tuple[Text, ...] = ()
    evidence_ids: tuple[Text, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def check_rule(self) -> Self:
        if self.subtype_id and not self.category_id:
            raise ValueError("subtype requires a category")
        unique_ids(self.required_attributes, "required attribute")
        unique_ids(self.evidence_ids, "evidence_id")
        return self
