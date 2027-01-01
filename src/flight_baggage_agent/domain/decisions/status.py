from enum import StrEnum


class DecisionStatus(StrEnum):
    ALLOWED = "allowed"
    PROHIBITED = "prohibited"
    CONDITIONAL = "conditional"
    AIRLINE_APPROVAL_REQUIRED = "airline_approval_required"
    INSUFFICIENT_INFORMATION = "insufficient_information"
    MANUAL_REVIEW = "manual_review"


class ProcessingStatus(StrEnum):
    COMPLETED = "completed"
    NEEDS_INFORMATION = "needs_information"
    NEEDS_REVIEW = "needs_review"
