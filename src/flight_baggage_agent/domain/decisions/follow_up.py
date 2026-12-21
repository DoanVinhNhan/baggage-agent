"""Questions refer to stable entity IDs across turns."""

from pydantic import Field

from ..models.base import Target, Text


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
