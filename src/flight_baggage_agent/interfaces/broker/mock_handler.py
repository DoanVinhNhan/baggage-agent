"""MockBaggageHandlerV1 exercises the current card. The original handler is v0 only."""

from __future__ import annotations

from typing import Any, get_args

from pydantic import ValidationError

from flight_baggage_agent.application.ports.baggage import AGENT_ID, Capability
from flight_baggage_agent.application.ports.broker import Envelope
from flight_baggage_agent.interfaces.contracts import v1
from flight_baggage_agent.interfaces.contracts.v0 import (
    CONTRACT_VERSION,
    CheckResult,
    Decision,
    ItemResult,
    Operation,
    RequestPayload,
    ResponsePayload,
    error_response,
    is_supported_version,
)

_OPERATIONS = frozenset(get_args(Operation))
_BAGGAGE_TYPE = {
    "check_cabin_item": "cabin",
    "check_cabin_baggage": "cabin",
    "check_checked_item": "checked",
    "check_checked_baggage": "checked",
}
MOCK_SUMMARY = (
    "Phản hồi mô phỏng: Agent chưa áp dụng quy định thật. "
    "Không dùng kết quả này để quyết định mang vật phẩm lên máy bay."
)


class MockBaggageHandler:
    def handle(self, envelope: Envelope) -> list[Envelope]:
        if envelope.type != "request":
            return []  # replies addressed to us are not handled in v0
        response = self._respond(envelope.payload)
        return [envelope.reply(payload=response.to_payload())]

    def _respond(self, payload: dict[str, Any]) -> ResponsePayload:
        version = payload.get("contract_version")
        if isinstance(version, str) and not is_supported_version(version):
            return error_response(
                "unsupported_contract_version",
                f"contract_version {version} is not supported; use {CONTRACT_VERSION}",
            )
        operation = payload.get("operation")
        if isinstance(operation, str) and operation not in _OPERATIONS:
            return error_response(
                "unsupported_operation", f"operation {operation} is not supported"
            )

        try:
            request = RequestPayload.model_validate(payload)
        except ValidationError as err:
            return error_response(
                "invalid_payload",
                "payload does not match contract v0",
                operation=operation if operation in _OPERATIONS else None,  # type: ignore[arg-type]
                details=_safe_errors(err),
            )

        items = [
            ItemResult(
                item_id=item.item_id or f"item-{index + 1}",
                raw_name=item.raw_name,
                decision="manual_review_required",
            )
            for index, item in enumerate(request.input.items)
        ]
        result = CheckResult(
            decision=Decision(status="manual_review_required", summary=MOCK_SUMMARY),
            baggage_type=_BAGGAGE_TYPE.get(request.operation),  # type: ignore[arg-type]
            items=items,
            manual_review_required=True,
            warnings=["mock_response"],
            mock=True,
        )
        return ResponsePayload(
            contract_version=CONTRACT_VERSION,
            operation=request.operation,
            status="ok",
            result=result,
        )


def internal_error_reply(envelope: Envelope, err: Exception) -> list[Envelope]:
    """Error reply for BrokerWorker(error_reply=...) when a request is given up."""
    if envelope.type != "request":
        return []
    response = error_response(
        "internal_error",
        "the agent could not process this request; try again later",
        retryable=True,
    )
    return [envelope.reply(payload=response.to_payload())]


def _safe_errors(err: ValidationError) -> list[dict[str, Any]]:
    # Only location and error type: never echo user input back.
    return [
        {"field": ".".join(str(part) for part in e["loc"]), "error": e["type"]}
        for e in err.errors(include_input=False, include_url=False)
    ]


class MockBaggageHandlerV1:
    """Exercise the v1 contract without a model, database or partner traffic."""

    def handle(self, envelope: Envelope) -> list[Envelope]:
        if (envelope.type != "request" or envelope.recipient != AGENT_ID
                or envelope.sender == AGENT_ID):
            return []
        parsed = v1.parse_request(envelope.payload, envelope.sender)
        if isinstance(parsed, v1.ErrorPayload):
            body = parsed
        elif not (envelope.conversation_id or "").strip():
            body = v1.error("invalid_conversation", "Cần conversation_id để nối lượt.")
        else:
            request, _ = parsed
            subject = {
                Capability.AGENT: "kiểm tra tổng hợp hành lý theo hành trình",
                Capability.CHECK: "kiểm tra cách mang vật phẩm",
                Capability.ALLOWANCE: "đối chiếu hạn mức theo vé",
                Capability.PACKING: "tư vấn soạn đồ theo chuyến đi",
            }[request.capability]
            body = v1.AnswerPayload(
                contract_version=v1.CONTRACT_VERSION, capability=request.capability,
                status="insufficient_information", mock=True, sources=[], contributors=[],
                answer=f"Mô phỏng yêu cầu {subject}. Chưa tra cứu hoặc gọi đối tác.",
            )
        return [envelope.reply(payload=body.model_dump(mode="json"))]
