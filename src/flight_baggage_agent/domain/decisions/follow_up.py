"""Questions refer to stable entity IDs across turns."""

from typing import Self

from pydantic import Field, model_validator

from ..models.base import DomainModel, Text


class Target(DomainModel):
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


class MissingInformation(Target):
    attribute_name: Text
    reason: Text

    @property
    def key(self) -> tuple[str | None, str | None, str | None, str]:
        return self.item_id, self.baggage_id, self.segment_id, self.attribute_name


class FollowUpQuestion(MissingInformation):
    question_id: Text
    question: Text
    priority: int = Field(default=0, ge=0, strict=True)
