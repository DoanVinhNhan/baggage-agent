"""One turn of free text and its normalized, possibly incomplete, context."""

from typing import Self

from pydantic import AwareDatetime, model_validator

from .baggage import BaggageCollection
from .base import DomainModel, RawText, Text, check_references, unique_ids
from .intent import BaggageType, Intent, ItemLocation
from .item import Item
from .passenger import PassengerContext
from .trip import Trip


class AgentInput(DomainModel):
    conversation_id: Text
    raw_text: RawText
    locale: Text = "vi-VN"
    received_at: AwareDatetime | None = None
    trip: Trip | None = None
    passenger: PassengerContext | None = None
    intent_hint: Intent | None = None


class NormalizedInput(DomainModel):
    original_input: AgentInput
    intent: Intent | None = None
    items: tuple[Item, ...] = ()
    baggage: BaggageCollection | None = None
    trip: Trip | None = None
    passenger: PassengerContext | None = None
    unresolved_mentions: tuple[RawText, ...] = ()

    @property
    def item_ids(self) -> set[str]:
        return {item.item_id for item in self.items}

    @property
    def baggage_ids(self) -> set[str]:
        return {p.baggage_id for p in self.baggage.pieces} if self.baggage else set()

    @property
    def effective_trip(self) -> Trip | None:
        return self.trip or self.original_input.trip

    @property
    def segment_ids(self) -> set[str]:
        trip = self.effective_trip
        return {leg.segment_id for leg in trip.segments} if trip else set()

    @model_validator(mode="after")
    def check_packing(self) -> Self:
        ids = unique_ids(tuple(i.item_id for i in self.items), "item_id")
        locations = {i.item_id: i.location for i in self.items}
        for piece in self.baggage.pieces if self.baggage else ():
            check_references(piece.item_ids, ids, "item_id")
            if (
                self.intent
                and piece.baggage_type
                and piece.baggage_type != self.intent.baggage_type
            ):
                raise ValueError("piece conflicts with check intent")
            kind = piece.baggage_type or (self.intent.baggage_type if self.intent else None)
            if piece.personal_item and kind == BaggageType.CHECKED:
                raise ValueError("personal item conflicts with checked intent")
            for item_id in piece.item_ids:
                location = locations[item_id]
                if location == ItemLocation.ON_PERSON:
                    raise ValueError("on-person item cannot be packed")
                if location is not None and kind is not None:
                    if (location == ItemLocation.CHECKED) != (kind == BaggageType.CHECKED):
                        raise ValueError("item location conflicts with piece")
        return self
