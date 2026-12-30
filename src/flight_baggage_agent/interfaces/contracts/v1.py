"""Broker payloads for team_2_baggage. Transport IDs live in the envelope."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator

from flight_baggage_agent.application.ports.baggage import AGENT_ID, CONTEXT_PREFIX, MAX_PATH, Capability

CONTRACT_VERSION = "1.0.0"
Version = Literal["1.0.0"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
ErrorCode = Literal[
    "invalid_payload", "unsupported_contract_version", "unsupported_capability",
    "invalid_conversation", "routing_loop", "service_unavailable",
]


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


AgentId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]


class RequestPayload(_Payload):
    via: tuple[AgentId, ...] = Field(default=(), max_length=MAX_PATH)
    contract_version: Version
    capability: Capability
    question: Text = Field(max_length=12000)
    context: Text | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def check_length(self):
        size = len(self.question) + (len(CONTEXT_PREFIX) + len(self.context) if self.context else 0)
        if size > 12000:
            raise ValueError("Câu hỏi và ngữ cảnh vượt quá 12.000 ký tự.")
        return self

    def route(self, sender: str) -> tuple[str, ...]:
        # The authenticated sender takes precedence over the route supplied by a peer.
        path = self.via if self.via and self.via[-1] == sender else (*self.via, sender)
        if not sender.strip() or AGENT_ID in path or len(set(path)) != len(path) or len(path) >= MAX_PATH:
            raise ValueError("Đường gọi đã lặp hoặc quá dài.")
        return (*path, AGENT_ID)


class Source(_Payload):
    label: Text
    title: str
    locator: str
    url: str
    version: str
    advisory: bool


class Contributor(_Payload):
    agent_id: AgentId
    capability: Text


class _Answer(_Payload):
    mock: bool
    contributors: list[Contributor]
    contract_version: Version
    capability: Capability
    answer: Text
    sources: list[Source]


class AnswerPayload(_Answer):
    status: Literal["ok", "insufficient_information"]


class ClarificationPayload(_Answer):
    status: Literal["needs_information"]
    next_question: Text


class ErrorInfo(_Payload):
    code: ErrorCode
    message: Text
    retryable: bool


class ErrorPayload(_Payload):
    contract_version: Version
    status: Literal["error"]
    error: ErrorInfo


ResponsePayload = Annotated[
    AnswerPayload | ClarificationPayload | ErrorPayload, Field(discriminator="status")
]
RESPONSE = TypeAdapter(ResponsePayload)


def error(code: ErrorCode, message: str) -> ErrorPayload:
    return ErrorPayload(
        contract_version=CONTRACT_VERSION, status="error",
        error=ErrorInfo(code=code, message=message, retryable=code == "service_unavailable"),
    )


def parse_request(payload: dict, sender: str) -> tuple[RequestPayload, tuple[str, ...]] | ErrorPayload:
    if "contract_version" in payload and payload["contract_version"] != CONTRACT_VERSION:
        return error("unsupported_contract_version", "Dùng hợp đồng 1.0.0.")
    if "capability" in payload and payload["capability"] not in tuple(Capability):
        return error("unsupported_capability", "Dịch vụ chưa được hỗ trợ.")
    try:
        request = RequestPayload.model_validate(payload)
    except ValueError:
        return error("invalid_payload", "Kiểm tra phiên bản, mã dịch vụ và câu hỏi.")
    try:
        return request, request.route(sender)
    except ValueError:
        return error("routing_loop", "Đường gọi đã lặp hoặc quá dài.")
