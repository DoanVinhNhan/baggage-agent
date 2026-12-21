"""Travel context, including partial itineraries and codeshares."""

from datetime import date
from enum import StrEnum
from typing import Annotated, Self

from pydantic import StringConstraints, model_validator

from .attribute import Quantity, Weight
from .base import DomainModel, Text, unique_ids

CarrierCode = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9]{2}$")]
CountryCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]
AirportCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]


class RouteType(StrEnum):
    DOMESTIC = "domestic"
    INTERNATIONAL = "international"
    MIXED = "mixed"


class Place(DomainModel):
    name: Text | None = None
    airport: AirportCode | None = None
    country: CountryCode | None = None


class Allowance(DomainModel):
    pieces: Quantity = Quantity()
    per_piece_kg: Weight = Weight()
    total_kg: Weight = Weight()


class FlightSegment(DomainModel):
    segment_id: Text
    flight_number: Text | None = None
    departure_date: date | None = None
    origin: Place | None = None
    destination: Place | None = None
    marketing_carrier: CarrierCode | None = None
    operating_carrier: CarrierCode | None = None
    cabin_class: Text | None = None
    fare_family: Text | None = None
    purchased_allowance: Allowance | None = None


class Trip(DomainModel):
    route_type: RouteType | None = None
    mentioned_carrier: Text | None = None
    segments: tuple[FlightSegment, ...] = ()

    @model_validator(mode="after")
    def distinct_segments(self) -> Self:
        unique_ids(tuple(s.segment_id for s in self.segments), "segment_id")
        return self
