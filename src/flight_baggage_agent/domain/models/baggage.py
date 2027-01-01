"""Piece-level measurements are separate from totals declared by the passenger."""

from typing import Self

from pydantic import StrictBool, model_validator

from .attribute import Length, Quantity, Weight
from .base import DomainModel, Text, unique_ids
from .intent import BaggageType
from .item import PackagingProperties


class Dimensions(DomainModel):
    length_cm: Length = Length()
    width_cm: Length = Length()
    height_cm: Length = Length()
    linear_cm: Length = Length()


class BaggagePiece(DomainModel):
    baggage_id: Text
    baggage_type: BaggageType | None = None
    personal_item: StrictBool | None = None
    weight_kg: Weight = Weight()
    dimensions: Dimensions | None = None
    packaging: PackagingProperties | None = None
    item_ids: tuple[Text, ...] = ()
    contents_complete: StrictBool | None = None

    @model_validator(mode="after")
    def check_piece(self) -> Self:
        unique_ids(self.item_ids, "item_id")
        if self.personal_item and self.baggage_type == BaggageType.CHECKED:
            raise ValueError("a cabin personal item cannot be a checked piece")
        return self


class BaggageCollection(DomainModel):
    pieces: tuple[BaggagePiece, ...] = ()
    declared_count: Quantity = Quantity()
    declared_weight_kg: Weight = Weight()
    pieces_complete: StrictBool | None = None

    @model_validator(mode="after")
    def check_collection(self) -> Self:
        unique_ids(tuple(p.baggage_id for p in self.pieces), "baggage_id")
        unique_ids(tuple(i for p in self.pieces for i in p.item_ids), "item_id")
        count = self.declared_count.value
        if count is not None and (
            count < len(self.pieces) or (self.pieces_complete and count != len(self.pieces))
        ):
            raise ValueError("declared count contradicts the list of pieces")
        return self
