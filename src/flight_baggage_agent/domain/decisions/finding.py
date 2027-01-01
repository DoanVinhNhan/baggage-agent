"""Explanations and source conflicts supplied by the future rule evaluator."""

from pydantic import Field

from ..models.base import Target, Text


class Finding(Target):
    reason: Text
    evidence_ids: tuple[Text, ...] = ()
    rule_id: Text | None = None


class Condition(Finding):
    requirement: Text


class Violation(Finding):
    code: Text


class Recommendation(Finding):
    action: Text


class EvidenceConflict(Finding):
    evidence_ids: tuple[Text, ...] = Field(min_length=2)
