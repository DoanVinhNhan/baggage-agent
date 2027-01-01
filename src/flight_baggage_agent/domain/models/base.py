"""Shared validation for immutable domain snapshots."""

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


class DomainModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


Text = Annotated[str, StringConstraints(min_length=1)]
# Keep the original spelling and whitespace, including offsets for later extraction.
RawText = Annotated[str, StringConstraints(strip_whitespace=False, pattern=r"\S")]
Confidence = Annotated[float, Field(ge=0, le=1, strict=True)]
Count = Annotated[int, Field(gt=0, strict=True)]


def unique_ids(values: tuple[str, ...], field: str) -> set[str]:
    ids = set(values)
    if len(ids) != len(values):
        raise ValueError(f"duplicate {field}")
    return ids


def check_references(values: tuple[str, ...], known: set[str], field: str) -> None:
    if unique_ids(values, field) - known:
        raise ValueError(f"unknown {field}")


class Target(DomainModel):
    """An item or piece, optionally restricted to one leg of the trip."""

    item_id: Text | None = None
    baggage_id: Text | None = None
    segment_id: Text | None = None

    @model_validator(mode="after")
    def single_subject(self) -> Self:
        if self.item_id and self.baggage_id:
            raise ValueError("choose one item or one baggage piece")
        return self

    def check_target(self, items: set[str], bags: set[str], segments: set[str]) -> None:
        for key, ids in (("item_id", items), ("baggage_id", bags), ("segment_id", segments)):
            value = getattr(self, key)
            if value is not None and value not in ids:
                raise ValueError(f"unknown {key}")
