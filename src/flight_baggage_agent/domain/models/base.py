"""Shared validation for immutable domain snapshots."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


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
