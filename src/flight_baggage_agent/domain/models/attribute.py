"""Typed observations. Units describe the normalized value, not the raw input."""

from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Generic, Literal, Self, TypeVar

from pydantic import Field, StrictBool, model_validator

from .base import Confidence, Count, DomainModel, RawText, Text

T = TypeVar("T")


class AttributeState(StrEnum):
    PROVIDED = "provided"
    INFERRED = "inferred"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class Attribute(DomainModel, Generic[T]):
    value: T | None = None
    raw_value: RawText | None = None
    unit: Text | None = None
    state: AttributeState = AttributeState.UNKNOWN
    source: Text | None = None
    method: Text | None = None
    confidence: Confidence | None = None
    confirmed: StrictBool = False

    @model_validator(mode="after")
    def validate_observation(self) -> Self:
        if self.state in (AttributeState.UNKNOWN, AttributeState.NOT_APPLICABLE):
            if self.value is not None or self.confirmed:
                raise ValueError("an absent value cannot be set or confirmed")
        elif self.value is None:
            raise ValueError("a provided or inferred attribute requires a value")
        if self.state == AttributeState.INFERRED:
            if not self.source or not self.method or self.confidence is None:
                raise ValueError("inference requires source, method and confidence")
        return self


Quantity = Attribute[Count]
Flag = Attribute[StrictBool]
Description = Attribute[Text]
PositiveAmount = Annotated[Decimal, Field(gt=0)]
NonNegativeAmount = Annotated[Decimal, Field(ge=0)]


class Weight(Attribute[PositiveAmount]):
    unit: Literal["kg"] = "kg"


class Length(Attribute[PositiveAmount]):
    unit: Literal["cm"] = "cm"


class Volume(Attribute[PositiveAmount]):
    unit: Literal["ml"] = "ml"


class LiquidAmount(Attribute[NonNegativeAmount]):
    """An empty container can have zero content but a positive capacity."""

    unit: Literal["ml"] = "ml"


class Energy(Attribute[PositiveAmount]):
    unit: Literal["Wh"] = "Wh"


class Charge(Attribute[PositiveAmount]):
    unit: Literal["mAh"] = "mAh"


class Voltage(Attribute[PositiveAmount]):
    unit: Literal["V"] = "V"
