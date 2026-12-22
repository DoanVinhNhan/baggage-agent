"""Per-piece and total arithmetic. No airline defaults or inferred allowances."""

from decimal import Decimal
from typing import Annotated

from pydantic import Field

from flight_baggage_agent.domain.models.base import DomainModel, Text
from flight_baggage_agent.domain.models.intent import BaggageType
from flight_baggage_agent.domain.models.trip import Allowance

Size = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=5)]
Sides = tuple[Size, Size, Size]


class Piece(DomainModel):
    name: Text
    baggage_type: BaggageType
    weight_kg: Size | None = None
    dimensions_cm: Sides | None = None
    items: tuple[Text, ...] = Field(default=(), max_length=100)


class Limits(DomainModel):
    pieces: int | None = Field(None, ge=0, strict=True)
    total_kg: Size | None = None
    per_piece_kg: Size | None = None
    max_linear_cm: Size | None = None
    max_dimensions_cm: Sides | None = None

    @classmethod
    def ticket(cls, allowance: Allowance):
        return cls(
            **{key: getattr(allowance, key).value for key in ("pieces", "total_kg", "per_piece_kg")}
        )


def assess(pieces: tuple[Piece, ...], kind: BaggageType, limits: Limits) -> dict:
    bags = [b for b in pieces if b.baggage_type == kind]
    if not bags:
        raise ValueError("Chưa có kiện thuộc loại hành lý này.")
    rows = []
    for bag in bags:
        kg = bag.weight_kg
        row = {"name": bag.name, "weight_kg": kg, "items": bag.items}
        if limits.per_piece_kg is not None and kg is not None:
            row["excess_kg"] = max(kg - limits.per_piece_kg, 0)
            row["spare_kg"] = max(limits.per_piece_kg - kg, 0)
        if bag.dimensions_cm:
            row["linear_cm"] = sum(bag.dimensions_cm)
            if limits.max_linear_cm:
                row["excess_cm"] = max(row["linear_cm"] - limits.max_linear_cm, 0)
            if limits.max_dimensions_cm:
                row["axis_excess_cm"] = [
                    max(a - b, 0)
                    for a, b in zip(
                        sorted(bag.dimensions_cm, reverse=True),
                        sorted(limits.max_dimensions_cm, reverse=True),
                        strict=True,
                    )
                ]
        rows.append(row)
    weights = [b.weight_kg for b in bags if b.weight_kg is not None]
    total = sum(weights) if len(weights) == len(bags) else None
    result = {
        "pieces": rows,
        "count": len(bags),
        "total_kg": total,
        "baggage_type": kind,
        "limits": limits.model_dump(exclude_none=True),
    }
    if limits.pieces is not None:
        result["extra_pieces"] = max(0, len(bags) - limits.pieces)
    if limits.total_kg is not None and total is not None:
        result["total_excess_kg"] = max(0, total - limits.total_kg)
    if limits.per_piece_kg and total is not None:
        # A lower bound on moving divisible weight, not a proposed move of any physical item.
        overflow = sum(row["excess_kg"] for row in rows)
        available = sum(row["spare_kg"] for row in rows)
        result["can_redistribute_weight"] = (
            available >= overflow
            and not result.get("total_excess_kg")
            and not result.get("extra_pieces")
        )
        if result["can_redistribute_weight"]:
            result["minimum_transfer_kg"] = overflow
    return result
