"""Validated internal output. This module does not decide which rules apply."""

from typing import Self

from pydantic import StrictBool, model_validator

from ..models.base import Confidence, DomainModel, Text, check_references, unique_ids
from ..models.evidence import Evidence
from ..models.input import NormalizedInput
from ..models.intent import ItemLocation
from .finding import Condition, EvidenceConflict, Recommendation, Violation
from .follow_up import FollowUpQuestion, MissingInformation
from .status import DecisionStatus, ProcessingStatus

UNRESOLVED = {DecisionStatus.INSUFFICIENT_INFORMATION, DecisionStatus.MANUAL_REVIEW}


class CheckResult(DomainModel):
    status: DecisionStatus
    reason: Text
    evidence_ids: tuple[Text, ...] = ()
    conditions: tuple[Condition, ...] = ()
    violations: tuple[Violation, ...] = ()
    confidence: Confidence | None = None

    @model_validator(mode="after")
    def validate_decision(self) -> Self:
        if self.status not in UNRESOLVED and not self.evidence_ids:
            raise ValueError("a substantive decision requires evidence")
        if self.status == DecisionStatus.ALLOWED and self.violations:
            raise ValueError("an allowed result cannot contain violations")
        if self.status == DecisionStatus.CONDITIONAL and not self.conditions:
            raise ValueError("a conditional result must describe its conditions")
        for finding in (*self.conditions, *self.violations):
            check_references(finding.evidence_ids, set(self.evidence_ids), "supporting evidence_id")
        return self


class ItemResult(CheckResult):
    item_id: Text


class BaggageResult(CheckResult):
    baggage_id: Text
    item_safety: CheckResult | None = None
    weight: CheckResult | None = None
    dimensions: CheckResult | None = None
    allowance: CheckResult | None = None

    @property
    def checks(self) -> tuple[CheckResult, ...]:
        return tuple(
            c
            for c in (self.item_safety, self.weight, self.dimensions, self.allowance)
            if c is not None
        )


class AgentOutput(DomainModel):
    normalized_input: NormalizedInput
    processing_status: ProcessingStatus
    overall_decision: CheckResult
    item_results: tuple[ItemResult, ...] = ()
    baggage_results: tuple[BaggageResult, ...] = ()
    missing_information: tuple[MissingInformation, ...] = ()
    next_question: FollowUpQuestion | None = None
    recommendations: tuple[Recommendation, ...] = ()
    conflicts: tuple[EvidenceConflict, ...] = ()
    evidence: tuple[Evidence, ...] = ()
    synthetic: StrictBool = False

    @model_validator(mode="after")
    def validate_references(self) -> Self:
        context = self.normalized_input
        items, bags, segments = context.item_ids, context.baggage_ids, context.segment_ids
        check_references(tuple(r.item_id for r in self.item_results), items, "item_id")
        check_references(tuple(r.baggage_id for r in self.baggage_results), bags, "baggage_id")
        sources = unique_ids(tuple(e.evidence_id for e in self.evidence), "evidence_id")
        for e in self.evidence:
            if e.segment_id and e.segment_id not in segments:
                raise ValueError("unknown evidence segment_id")
            if (e.verification_status == "synthetic_test_fixture") != self.synthetic:
                raise ValueError("synthetic evidence must be isolated from real sources")
        for check in self._all_checks():
            check_references(check.evidence_ids, sources, "evidence_id")
            for finding in (*check.conditions, *check.violations):
                finding.check_target(items, bags, segments)
                if (
                    isinstance(check, ItemResult)
                    and finding.item_id
                    and finding.item_id != check.item_id
                ):
                    raise ValueError("finding belongs to another item")
        for finding in (*self.recommendations, *self.conflicts):
            finding.check_target(items, bags, segments)
            check_references(finding.evidence_ids, sources, "evidence_id")
        for missing in self.missing_information:
            missing.check_target(items, bags, segments)
        if self.next_question and self.next_question.key not in {
            m.key for m in self.missing_information
        }:
            raise ValueError("next_question must address a missing attribute of the same target")
        return self

    def _all_checks(self) -> tuple[CheckResult, ...]:
        return (
            self.overall_decision,
            *self.item_results,
            *self.baggage_results,
            *(c for b in self.baggage_results for c in b.checks),
        )

    @model_validator(mode="after")
    def validate_progress(self) -> Self:
        status = self.processing_status
        overall = self.overall_decision.status
        if self.conflicts and status != ProcessingStatus.NEEDS_REVIEW:
            raise ValueError("an unresolved conflict requires review")
        if status == ProcessingStatus.NEEDS_INFORMATION:
            if not self.next_question:
                raise ValueError("needs_information requires next_question")
            if overall not in (DecisionStatus.INSUFFICIENT_INFORMATION, DecisionStatus.PROHIBITED):
                raise ValueError("pending information is incompatible with overall status")
        elif self.next_question:
            raise ValueError("next_question is only valid when awaiting information")
        if status == ProcessingStatus.NEEDS_REVIEW:
            if overall != DecisionStatus.MANUAL_REVIEW:
                raise ValueError("needs_review requires manual_review")
        if status == ProcessingStatus.COMPLETED:
            if self.missing_information or any(c.status in UNRESOLVED for c in self._all_checks()):
                raise ValueError("completed output has unresolved checks")
            self._check_coverage()
        return self

    def _check_coverage(self) -> None:
        context = self.normalized_input
        if not context.intent or context.unresolved_mentions:
            raise ValueError("completed output requires a resolved intent and mentions")
        if not context.intent.whole_baggage and not context.items:
            raise ValueError("item check requires at least one item")
        if context.intent.whole_baggage and not context.baggage:
            raise ValueError("baggage check requires baggage context")
        if len(self.item_results) != len(context.items):
            raise ValueError("completed output requires all item results")
        if context.intent.whole_baggage and len(self.baggage_results) != len(context.baggage_ids):
            raise ValueError("completed output requires all baggage results")
        if self.overall_decision.status != DecisionStatus.PROHIBITED and any(
            c.status == DecisionStatus.PROHIBITED for c in self._all_checks()
        ):
            raise ValueError("overall decision contradicts a prohibition")
        if self.overall_decision.status == DecisionStatus.ALLOWED:
            if any(c.status != DecisionStatus.ALLOWED for c in self._all_checks()):
                raise ValueError("allowed overall decision contradicts a supporting check")
            if context.intent.whole_baggage:
                self._check_allowed_baggage()

    def _check_allowed_baggage(self) -> None:
        context = self.normalized_input
        bags = context.baggage
        if not self.baggage_results or any(len(b.checks) < 4 for b in self.baggage_results):
            raise ValueError(
                "allowed baggage needs safety, weight, dimensions and allowance checks"
            )
        if (
            not bags
            or not bags.pieces_complete
            or not all(b.contents_complete for b in bags.pieces)
        ):
            raise ValueError("allowed baggage requires a complete inventory")
        packed = {item_id for b in bags.pieces for item_id in b.item_ids}
        if any(
            i.item_id not in packed and i.location != ItemLocation.ON_PERSON for i in context.items
        ):
            raise ValueError("allowed baggage cannot have unassigned items")

    @model_validator(mode="after")
    def validate_decision_sources(self) -> Self:
        intent = self.normalized_input.intent
        trip = self.normalized_input.effective_trip
        dates = {s.segment_id: s.departure_date for s in trip.segments} if trip else {}
        sources = {e.evidence_id: e for e in self.evidence}
        for check in self._all_checks():
            if check.status in UNRESOLVED:
                continue
            if not intent:
                raise ValueError("a substantive decision requires a resolved intent")
            for ref in check.evidence_ids:
                e = sources[ref]
                if e.baggage_scope not in (intent.baggage_type, "both"):
                    raise ValueError("decision evidence has incompatible baggage scope")
                if e.verification_status not in ("verified", "synthetic_test_fixture"):
                    raise ValueError("decision evidence must be verified")
                if e.effective_status != "active" or e.authority_tier == 5:
                    raise ValueError("decision evidence must be active and external")
                # An unscoped citation must cover all known legs of the check.
                applicable_dates = (dates[e.segment_id],) if e.segment_id else dates.values()
                for day in applicable_dates:
                    if day and (
                        (e.effective_from and day < e.effective_from)
                        or (e.effective_to and day > e.effective_to)
                    ):
                        raise ValueError("flight date outside decision evidence validity")
        return self
