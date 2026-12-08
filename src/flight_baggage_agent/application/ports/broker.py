"""Port for the shared message Broker (Broker Pull model).

Wire format and semantics follow the Broker team's guide
(message-broker/docs/HUONG-DAN-KET-NOI.md, 2026-11-23) and the Auth guide
(2026-12-01):

- Envelope: message_id, timestamp, from, to, type, payload (+ optional
  conversation_id, reply_to). ``type`` is request | response | final.
- send -> 202; resending the same message_id with the same content is a
  harmless duplicate; same id with different content -> 409.
- receive returns pending messages; a message not ACKed is redelivered
  (about 5 s later). Delivery is at-least-once, so consumers must dedup.
- ack status "success" stops redelivery; "failed" asks for redelivery.
- ``from`` on send and ``agent_id`` on receive/ack must equal the JWT subject.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal, Protocol, get_args

MessageType = Literal["request", "response", "final"]
AckStatus = Literal["success", "failed"]

MESSAGE_TYPES: frozenset[str] = frozenset(get_args(MessageType))


# -- errors -----------------------------------------------------------------


class BrokerError(Exception):
    """Base Broker error. Messages never contain tokens or secrets."""


class InvalidEnvelopeError(BrokerError):
    """Envelope is malformed (missing field, bad type, payload not an object)."""


class BrokerRejectedError(BrokerError):
    """400 from the Broker: request rejected as invalid."""


class BrokerUnauthorizedError(BrokerError):
    """401: missing/expired token, or still 401 after one token refresh."""


class BrokerForbiddenError(BrokerError):
    """403: missing scope, or from/agent_id does not match the token subject."""


class RecipientNotFoundError(BrokerError):
    """404 on send: recipient unknown to Broker and Registry."""


class UnknownMessageError(BrokerError):
    """404 on ack: no message with this message_id."""


class MessageConflictError(BrokerError):
    """409 on send: message_id already used for a different message."""


class BrokerUnavailableError(BrokerError):
    """Network error, timeout or 5xx. Transient: retry with backoff."""


# -- envelope ---------------------------------------------------------------


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class Envelope:
    message_id: str
    timestamp: str
    sender: str  # wire field "from"
    recipient: str  # wire field "to"
    type: MessageType
    payload: dict[str, Any] = field(default_factory=dict)
    conversation_id: str | None = None
    reply_to: str | None = None
    # Not part of the wire body on send (sent as X-Trace-Id header);
    # filled from the "trace_id" field on receive.
    trace_id: str | None = None

    @classmethod
    def new(
        cls,
        *,
        sender: str,
        recipient: str,
        type: MessageType,
        payload: dict[str, Any],
        conversation_id: str | None = None,
        reply_to: str | None = None,
        trace_id: str | None = None,
    ) -> Envelope:
        message_id = str(uuid.uuid4())
        return cls(
            message_id=message_id,
            timestamp=utc_now_iso(),
            sender=sender,
            recipient=recipient,
            type=type,
            payload=payload,
            conversation_id=conversation_id,
            reply_to=reply_to,
            trace_id=trace_id or uuid.uuid4().hex,
        )

    def reply(
        self, *, payload: dict[str, Any], type: MessageType = "response"
    ) -> Envelope:
        """Build the answer to this message: to=from, reply_to=message_id,
        same conversation_id and trace_id."""
        return Envelope.new(
            sender=self.recipient,
            recipient=self.sender,
            type=type,
            payload=payload,
            conversation_id=self.conversation_id,
            reply_to=self.message_id,
            trace_id=self.trace_id,
        )

    def to_wire(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "message_id": self.message_id,
            "timestamp": self.timestamp,
            "from": self.sender,
            "to": self.recipient,
            "type": self.type,
            "payload": self.payload,
        }
        if self.conversation_id is not None:
            body["conversation_id"] = self.conversation_id
        if self.reply_to is not None:
            body["reply_to"] = self.reply_to
        return body

    @classmethod
    def from_wire(cls, data: Mapping[str, Any]) -> Envelope:
        if not isinstance(data, Mapping):
            raise InvalidEnvelopeError("envelope must be a JSON object")

        def required_str(name: str) -> str:
            value = data.get(name)
            if not isinstance(value, str) or not value.strip():
                raise InvalidEnvelopeError(f"missing or empty field: {name}")
            return value

        def optional_str(name: str) -> str | None:
            value = data.get(name)
            if value is None:
                return None
            if not isinstance(value, str):
                raise InvalidEnvelopeError(f"field must be a string: {name}")
            return value

        message_id = required_str("message_id")
        if message_id != message_id.strip():
            raise InvalidEnvelopeError("message_id has leading/trailing whitespace")
        timestamp = required_str("timestamp")
        try:
            datetime.fromisoformat(timestamp)
        except ValueError:
            raise InvalidEnvelopeError("timestamp is not ISO 8601") from None
        msg_type = required_str("type")
        if msg_type not in MESSAGE_TYPES:
            raise InvalidEnvelopeError(f"type must be one of {sorted(MESSAGE_TYPES)}")
        payload = data.get("payload")
        if not isinstance(payload, dict):
            raise InvalidEnvelopeError("payload must be a JSON object")

        return cls(
            message_id=message_id,
            timestamp=timestamp,
            sender=required_str("from"),
            recipient=required_str("to"),
            type=msg_type,  # type: ignore[arg-type]
            payload=payload,
            conversation_id=optional_str("conversation_id"),
            reply_to=optional_str("reply_to"),
            trace_id=optional_str("trace_id"),
        )


@dataclass(frozen=True)
class SendResult:
    message_id: str
    duplicate: bool
    trace_id: str | None


# -- port ---------------------------------------------------------------------


class BrokerClient(Protocol):
    """Broker access bound to this agent's own agent_id."""

    @property
    def agent_id(self) -> str: ...

    def send(self, envelope: Envelope) -> SendResult:
        """POST /send. envelope.sender must equal agent_id."""
        ...

    def receive(self, *, wait_seconds: int = 20, limit: int = 10) -> list[Envelope]:
        """GET /receive for this agent. Long-polls up to wait_seconds."""
        ...

    def ack(self, message_id: str, status: AckStatus = "success") -> None:
        """POST /messages/{message_id}/ack for this agent."""
        ...
