"""In-memory fake of the shared Broker, for local runs and tests.

Reproduces the observable semantics of the real Broker (see the port module):
at-least-once delivery, redelivery ~5 s after receive when not ACKed,
redelivery after ``failed`` ACK, idempotent resend (duplicate=True), 409 on a
reused message_id with different content, 404 for unknown recipients,
403 when from/agent_id does not match the caller identity.

It does not block on ``wait_seconds``: receive returns immediately. Faults
can be injected per operation to test retry and reconnect paths.
"""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from flight_baggage_agent.application.ports.broker import (
    AckStatus,
    BrokerError,
    BrokerForbiddenError,
    BrokerRejectedError,
    Envelope,
    InvalidEnvelopeError,
    MessageConflictError,
    RecipientNotFoundError,
    SendResult,
    UnknownMessageError,
)

Operation = Literal["send", "receive", "ack"]


@dataclass
class _Stored:
    envelope: Envelope
    visible_at: float
    attempts: int = 0
    delivered: bool = False


class InMemoryBroker:
    def __init__(
        self,
        *,
        redelivery_delay: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._redelivery_delay = redelivery_delay
        self._clock = clock
        self._lock = threading.Lock()
        self._known_agents: set[str] = set()
        self._messages: dict[str, _Stored] = {}
        self._faults: dict[Operation, list[BrokerError]] = {"send": [], "receive": [], "ack": []}

    # -- test helpers ---------------------------------------------------------

    def register(self, *agent_ids: str) -> None:
        """Mark agents as known (registered at Registry or in the routing table)."""
        with self._lock:
            self._known_agents.update(agent_ids)

    def inject_failure(self, operation: Operation, error: BrokerError, times: int = 1) -> None:
        """Make the next ``times`` calls of ``operation`` raise ``error``."""
        with self._lock:
            self._faults[operation].extend([error] * times)

    def pending_for(self, agent_id: str) -> list[Envelope]:
        with self._lock:
            return [
                copy.deepcopy(s.envelope)
                for s in self._messages.values()
                if s.envelope.recipient == agent_id and not s.delivered
            ]

    def attempts(self, message_id: str) -> int:
        with self._lock:
            return self._messages[message_id].attempts

    def is_delivered(self, message_id: str) -> bool:
        with self._lock:
            return self._messages[message_id].delivered

    def sent_by(self, agent_id: str) -> list[Envelope]:
        with self._lock:
            return [
                copy.deepcopy(s.envelope)
                for s in self._messages.values()
                if s.envelope.sender == agent_id
            ]

    # -- broker operations (caller identity = authenticated agent_id) ---------

    def send(self, caller: str, envelope: Envelope) -> SendResult:
        with self._lock:
            self._raise_fault("send")
            try:
                Envelope.from_wire(envelope.to_wire())
            except InvalidEnvelopeError as err:
                raise BrokerRejectedError(str(err)) from None
            if envelope.sender != caller:
                raise BrokerForbiddenError("from does not match the token subject")
            if envelope.recipient not in self._known_agents:
                raise RecipientNotFoundError(f"recipient not found: {envelope.recipient}")

            trace_id = envelope.trace_id or f"trace-{envelope.message_id}"
            existing = self._messages.get(envelope.message_id)
            if existing is not None:
                if existing.envelope.to_wire() == envelope.to_wire():
                    return SendResult(envelope.message_id, True, existing.envelope.trace_id)
                raise MessageConflictError("message_id already used for a different message")

            stored = copy.deepcopy(envelope)
            object.__setattr__(stored, "trace_id", trace_id)
            self._messages[envelope.message_id] = _Stored(stored, visible_at=self._clock())
            return SendResult(envelope.message_id, False, trace_id)

    def receive(self, caller: str, agent_id: str, limit: int = 10) -> list[Envelope]:
        if not 1 <= limit <= 100:
            raise BrokerRejectedError("limit must be between 1 and 100")
        with self._lock:
            self._raise_fault("receive")
            if agent_id != caller:
                raise BrokerForbiddenError("agent_id does not match the token subject")
            # A pulling agent becomes known, as with the real Broker.
            self._known_agents.add(agent_id)
            now = self._clock()
            batch: list[Envelope] = []
            for stored in self._messages.values():
                if len(batch) >= limit:
                    break
                if (
                    stored.envelope.recipient == agent_id
                    and not stored.delivered
                    and stored.visible_at <= now
                ):
                    stored.attempts += 1
                    stored.visible_at = now + self._redelivery_delay
                    batch.append(copy.deepcopy(stored.envelope))
            return batch

    def ack(self, caller: str, agent_id: str, message_id: str, status: AckStatus) -> None:
        if status not in ("success", "failed"):
            raise BrokerRejectedError("status must be success or failed")
        with self._lock:
            self._raise_fault("ack")
            if agent_id != caller:
                raise BrokerForbiddenError("agent_id does not match the token subject")
            stored = self._messages.get(message_id)
            if stored is None:
                raise UnknownMessageError(f"unknown message_id: {message_id}")
            if stored.envelope.recipient != agent_id:
                raise BrokerForbiddenError("agent_id is not the recipient of this message")
            if status == "success":
                stored.delivered = True
            else:
                stored.visible_at = self._clock() + self._redelivery_delay

    def _raise_fault(self, operation: Operation) -> None:
        if self._faults[operation]:
            raise self._faults[operation].pop(0)


class InMemoryBrokerClient:
    """BrokerClient bound to one agent identity on an InMemoryBroker.

    ``identity`` plays the role of the JWT subject; it defaults to agent_id.
    Set it to something else to simulate a token/identity mismatch (403).
    """

    def __init__(self, broker: InMemoryBroker, agent_id: str, *, identity: str | None = None):
        self._broker = broker
        self._agent_id = agent_id
        self._identity = identity or agent_id

    @property
    def agent_id(self) -> str:
        return self._agent_id

    def send(self, envelope: Envelope) -> SendResult:
        return self._broker.send(self._identity, envelope)

    def receive(self, *, wait_seconds: int = 20, limit: int = 10) -> list[Envelope]:
        return self._broker.receive(self._identity, self._agent_id, limit)

    def ack(self, message_id: str, status: AckStatus = "success") -> None:
        self._broker.ack(self._identity, self._agent_id, message_id, status)
