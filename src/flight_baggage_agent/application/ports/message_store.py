"""Port for remembering which Broker messages were processed.

``message_id`` is the idempotency key. The Broker delivers at least once, so
the same message can arrive again (lost ACK, redelivery after 5 s). The store
keeps, per message_id:

- PENDING:     seen, handler not yet successful (counts failures)
- IN_PROGRESS: handler currently running
- HANDLED:     handler succeeded; outputs are stored so a redelivery resends
               the *same* envelopes (Broker answers duplicate=true) instead of
               running the handler again
- DONE:        outputs sent and ACKed; a redelivery is only ACKed again
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol

from flight_baggage_agent.application.ports.broker import Envelope


class MessageState(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    HANDLED = "handled"
    DONE = "done"


@dataclass(frozen=True)
class MessageRecord:
    message_id: str
    state: MessageState
    failures: int = 0
    outputs: tuple[Envelope, ...] = field(default_factory=tuple)


class ProcessedMessageStore(Protocol):
    def get(self, message_id: str) -> MessageRecord | None: ...

    def try_start(self, message_id: str) -> bool:
        """Atomically move a new or PENDING message to IN_PROGRESS.
        Return False if another state already owns it."""
        ...

    def record_failure(self, message_id: str) -> int:
        """Back to PENDING; return the total failure count."""
        ...

    def save_outputs(self, message_id: str, outputs: list[Envelope]) -> None:
        """Mark HANDLED and keep the outputs for idempotent resend."""
        ...

    def mark_done(self, message_id: str) -> None: ...
