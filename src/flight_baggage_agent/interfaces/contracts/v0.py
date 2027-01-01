"""Baggage Agent payload contract v0 (draft).

Single source of truth for the payload carried inside a Broker envelope
(``Envelope.payload``) and, later, the HTTP API body. JSON Schemas in
``contracts/v0/`` are generated from these models by
``scripts/dev/export_contract_schema.py``; a contract test fails when they
drift. Human-readable spec: ``contracts/v0/README.md``.

Version 0.x is a draft: minor bumps may break compatibility until v1.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CONTRACT_VERSION = "0.1.0"
SEMVER_PATTERN = r"^\d+\.\d+\.\d+$"

Operation = Literal[
    "check_cabin_item",
    "check_checked_item",
    "check_cabin_baggage",
    "check_checked_baggage",
    "detect_items",
    "get_policy_sources",
]

# Registry capability (Agent Card) -> operation in this contract.
CAPABILITY_OPERATIONS: dict[str, Operation] = {
    "baggage_check_cabin_item": "check_cabin_item",
    "baggage_check_checked_item": "check_checked_item",
    "baggage_check_cabin": "check_cabin_baggage",
    "baggage_check_checked": "check_checked_baggage",
    "baggage_detect_items": "detect_items",
    "baggage_policy_sources": "get_policy_sources",
}

DecisionStatus = Literal[
    "allowed",  # Được phép
    "not_allowed",  # Không được phép
    "allowed_with_conditions",  # Được phép có điều kiện
    "airline_approval_required",  # Cần hãng chấp thuận
    "insufficient_information",  # Chưa đủ thông tin
    "manual_review_required",  # Cần kiểm tra thủ công
]

BaggageType = Literal["cabin", "checked"]

ErrorCode = Literal[
    "invalid_payload",
    "unsupported_contract_version",
    "unsupported_operation",
    "internal_error",
]


class _Model(BaseModel):
    # Unknown fields are ignored: additive changes stay compatible.
    model_config = ConfigDict(extra="ignore")


# -- shared value objects ---------------------------------------------------


class Measurement(_Model):
    """Normalized value + unit, keeping the raw text for audit."""

    value: float
    unit: str = Field(min_length=1, description="Ví dụ: kg, cm, ml, Wh, mAh, V, %")
    raw: str | None = Field(default=None, description="Giá trị gốc người dùng nhập")


class Dimensions(_Model):
    length: float = Field(gt=0)
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    unit: str = "cm"
    raw: str | None = None


# -- request ------------------------------------------------------------------


class ItemInput(_Model):
    item_id: str | None = Field(
        default=None, description="Định danh ổn định trong một conversation; Agent tự tạo nếu thiếu"
    )
    raw_name: str = Field(min_length=1, description="Tên vật phẩm đúng như người dùng nhập")
    quantity: int | None = Field(default=None, ge=1)
    attributes: dict[str, Measurement | str | bool | float | int] = Field(
        default_factory=dict,
        description="Thuộc tính quyết định (dung tích, Wh, nồng độ...). Danh mục khóa: TBD (Nhân)",
    )


class TripInput(_Model):
    flight_date: date | None = None
    flight_number: str | None = None
    origin: str | None = Field(default=None, description="Mã IATA sân bay đi")
    destination: str | None = Field(default=None, description="Mã IATA sân bay đến")
    transit: list[str] = Field(default_factory=list, description="Mã IATA điểm quá cảnh")
    marketing_carrier: str | None = Field(default=None, description="Hãng bán vé (mã IATA)")
    operating_carrier: str | None = Field(default=None, description="Hãng khai thác (mã IATA)")
    cabin_class: str | None = None
    fare_family: str | None = None


class BaggagePiece(_Model):
    piece_id: str | None = None
    baggage_type: BaggageType | None = None
    weight: Measurement | None = None
    dimensions: Dimensions | None = None
    item_ids: list[str] = Field(default_factory=list)


class RequestInput(_Model):
    raw_text: str = Field(
        min_length=1, max_length=4000, description="Văn bản gốc của người dùng; luôn giữ để kiểm toán"
    )
    items: list[ItemInput] = Field(default_factory=list)
    trip: TripInput | None = None
    baggage: list[BaggagePiece] = Field(default_factory=list)
    locale: str = "vi"


class Answer(_Model):
    """Answer to a previous next_question, sent in a follow-up request
    with the same conversation_id."""

    question_id: str = Field(min_length=1)
    value: Measurement | str | bool | float | int


class RequestPayload(_Model):
    contract_version: str = Field(pattern=SEMVER_PATTERN)
    operation: Operation
    input: RequestInput
    answers: list[Answer] = Field(default_factory=list)


# -- response -------------------------------------------------------------------


class Source(_Model):
    source_id: str
    title: str
    publisher: str | None = None
    version: str | None = None
    effective_date: date | None = None
    url: str | None = None
    locator: str | None = Field(default=None, description="Trang, điều, mục trong tài liệu")


class Finding(_Model):
    """A condition to satisfy or a violation found."""

    code: str | None = None
    text: str
    item_id: str | None = None
    source_ids: list[str] = Field(default_factory=list)


class MissingInformation(_Model):
    field: str = Field(description="Đường dẫn thuộc tính, ví dụ items[0].attributes.capacity_wh")
    reason: str | None = None
    item_id: str | None = None


class NextQuestion(_Model):
    question_id: str
    text: str
    field: str
    expected_type: Literal["number", "text", "boolean", "choice"]
    unit: str | None = None
    options: list[str] = Field(default_factory=list)
    item_id: str | None = None


class ItemResult(_Model):
    item_id: str
    raw_name: str
    normalized_name: str | None = None
    decision: DecisionStatus
    conditions: list[Finding] = Field(default_factory=list)
    violations: list[Finding] = Field(default_factory=list)
    missing_information: list[MissingInformation] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)


class Decision(_Model):
    status: DecisionStatus
    summary: str


class CheckResult(_Model):
    decision: Decision
    baggage_type: BaggageType | None = None
    trip_scope: str | None = Field(default=None, description="Phạm vi hành trình đang xét")
    items: list[ItemResult] = Field(default_factory=list)
    conditions: list[Finding] = Field(default_factory=list)
    violations: list[Finding] = Field(default_factory=list)
    missing_information: list[MissingInformation] = Field(default_factory=list)
    next_question: NextQuestion | None = None
    recommended_actions: list[str] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0, le=1)
    manual_review_required: bool = False
    warnings: list[str] = Field(default_factory=list)
    mock: bool = Field(default=False, description="true khi kết quả đến từ handler mô phỏng")


class ErrorInfo(_Model):
    code: ErrorCode
    message: str
    retryable: bool = False
    details: list[dict[str, Any]] = Field(default_factory=list)


class ResponsePayload(_Model):
    contract_version: str = Field(pattern=SEMVER_PATTERN)
    operation: Operation | None = None
    status: Literal["ok", "error"]
    result: CheckResult | None = None
    error: ErrorInfo | None = None

    @model_validator(mode="after")
    def _status_matches_body(self) -> ResponsePayload:
        if self.status == "ok" and (self.result is None or self.error is not None):
            raise ValueError("status=ok requires result and no error")
        if self.status == "error" and (self.error is None or self.result is not None):
            raise ValueError("status=error requires error and no result")
        return self

    def to_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)


# -- helpers ---------------------------------------------------------------------


def is_supported_version(version: str) -> bool:
    """v0 rule: same major.minor as CONTRACT_VERSION (0.x minors may break)."""
    match = re.fullmatch(SEMVER_PATTERN, version or "")
    if not match:
        return False
    return version.split(".")[:2] == CONTRACT_VERSION.split(".")[:2]


def error_response(
    code: ErrorCode,
    message: str,
    *,
    operation: Operation | None = None,
    retryable: bool = False,
    details: list[dict[str, Any]] | None = None,
) -> ResponsePayload:
    return ResponsePayload(
        contract_version=CONTRACT_VERSION,
        operation=operation,
        status="error",
        error=ErrorInfo(code=code, message=message, retryable=retryable, details=details or []),
    )
