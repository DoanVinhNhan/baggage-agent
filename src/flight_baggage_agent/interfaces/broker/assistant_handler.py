"""Connect the Broker worker to the baggage agent (contract v1).

One session per (sender, conversation_id), so a peer can never read or continue
another peer's conversation by reusing its conversation_id. A failed turn raises
and leaves the session unchanged; the worker retries it and finally sends
``service_unavailable_reply``.

Replies from agents that our assistant asked go to ``on_reply``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from flight_baggage_agent.application.orchestrators.baggage_assistant import (
    AssistantSession,
    BaggageAssistant,
)
from flight_baggage_agent.application.ports.baggage import AGENT_ID
from flight_baggage_agent.application.ports.broker import Envelope
from flight_baggage_agent.interfaces.broker.baggage_handler import answer_request
from flight_baggage_agent.interfaces.contracts import v1


class SessionStore(Protocol):
    def get(self, sender: str, conversation_id: str) -> AssistantSession:
        """Return the live session, creating an empty one when needed."""
        ...


class AssistantHandler:
    def __init__(
        self,
        assistant: BaggageAssistant,
        sessions: SessionStore,
        *,
        on_reply: Callable[[Envelope], Any] | None = None,
    ) -> None:
        self._assistant = assistant
        self._sessions = sessions
        self._on_reply = on_reply

    def handle(self, envelope: Envelope) -> list[Envelope]:
        if envelope.type != "request" and self._on_reply is not None:
            self._on_reply(envelope)
        if not _is_peer_request(envelope):
            return []
        return [envelope.reply(payload=self._answer(envelope))]

    def _answer(self, envelope: Envelope) -> dict:
        # Validate first: a malformed request must not create a session.
        parsed = v1.parse_request(envelope.payload, envelope.sender)
        if isinstance(parsed, v1.ErrorPayload):
            return parsed.model_dump(mode="json")
        conversation_id = envelope.conversation_id or ""
        if not conversation_id.strip():
            return v1.error(
                "invalid_conversation", "Cần conversation_id để nối lượt."
            ).model_dump(mode="json")
        return answer_request(
            self._assistant,
            envelope.payload,
            sender=envelope.sender,
            trace_id=envelope.trace_id or envelope.message_id,
            session=self._sessions.get(envelope.sender, conversation_id),
        )


def service_unavailable_reply(envelope: Envelope, err: Exception) -> list[Envelope]:
    """For BrokerWorker(error_reply=...). Never exposes the error to the peer."""
    if not _is_peer_request(envelope):
        return []
    body = v1.error("service_unavailable", "Chưa xử lý được yêu cầu. Vui lòng thử lại sau.")
    return [envelope.reply(payload=body.model_dump(mode="json"))]


def _is_peer_request(envelope: Envelope) -> bool:
    return (
        envelope.type == "request"
        and envelope.recipient == AGENT_ID
        and envelope.sender != AGENT_ID
    )
