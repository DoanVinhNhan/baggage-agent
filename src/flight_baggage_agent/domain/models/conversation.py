"""Immutable conversation snapshots. Updating and persisting them is application logic."""

from typing import Self

from pydantic import Field, model_validator

from ..decisions.follow_up import FollowUpQuestion
from ..decisions.status import DecisionStatus
from .base import DomainModel, Target, Text, unique_ids
from .input import NormalizedInput


class PreviousDecision(Target):
    revision: int = Field(ge=1, strict=True)
    status: DecisionStatus
    evidence_ids: tuple[Text, ...] = ()


class ConversationState(DomainModel):
    normalized_input: NormalizedInput
    pending_question: FollowUpQuestion | None = None
    previous_decisions: tuple[PreviousDecision, ...] = ()
    revision: int = Field(default=1, ge=1, strict=True)

    @property
    def conversation_id(self) -> str:
        return self.normalized_input.original_input.conversation_id

    @model_validator(mode="after")
    def validate_state(self) -> Self:
        current = self.normalized_input
        if self.pending_question:
            self.pending_question.check_target(
                current.item_ids, current.baggage_ids, current.segment_ids
            )
        for previous in self.previous_decisions:
            if previous.revision >= self.revision:
                raise ValueError("previous decision must precede the current revision")
            unique_ids(previous.evidence_ids, "evidence_id")
        return self
