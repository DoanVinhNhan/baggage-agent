"""In-memory ProcessedMessageStore with TTL and size bound.

Records are lost when the process restarts; a restart may therefore
reprocess a message whose ACK was lost. Replace with a persistent store
(e.g. SQLite/Redis) when that matters.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import replace

from flight_baggage_agent.application.ports.broker import Envelope
from flight_baggage_agent.application.ports.message_store import MessageRecord, MessageState


class InMemoryMessageStore:
    def __init__(
        self,
        *,
        ttl_seconds: float = 24 * 3600,
        max_entries: int = 100_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        # message_id -> (record, last_update); ordered oldest update first
        self._records: OrderedDict[str, tuple[MessageRecord, float]] = OrderedDict()

    def get(self, message_id: str) -> MessageRecord | None:
        with self._lock:
            self._evict()
            entry = self._records.get(message_id)
            return entry[0] if entry else None

    def try_start(self, message_id: str) -> bool:
        with self._lock:
            self._evict()
            entry = self._records.get(message_id)
            if entry is None:
                self._put(MessageRecord(message_id, MessageState.IN_PROGRESS))
                return True
            record = entry[0]
            if record.state is not MessageState.PENDING:
                return False
            self._put(replace(record, state=MessageState.IN_PROGRESS))
            return True

    def record_failure(self, message_id: str) -> int:
        with self._lock:
            entry = self._records.get(message_id)
            failures = (entry[0].failures if entry else 0) + 1
            self._put(MessageRecord(message_id, MessageState.PENDING, failures))
            return failures

    def save_outputs(self, message_id: str, outputs: list[Envelope]) -> None:
        with self._lock:
            entry = self._records.get(message_id)
            failures = entry[0].failures if entry else 0
            self._put(MessageRecord(message_id, MessageState.HANDLED, failures, tuple(outputs)))

    def mark_done(self, message_id: str) -> None:
        with self._lock:
            entry = self._records.get(message_id)
            failures = entry[0].failures if entry else 0
            # Outputs are no longer needed once ACKed.
            self._put(MessageRecord(message_id, MessageState.DONE, failures))

    def __len__(self) -> int:
        with self._lock:
            return len(self._records)

    def _put(self, record: MessageRecord) -> None:
        self._records[record.message_id] = (record, self._clock())
        self._records.move_to_end(record.message_id)
        while len(self._records) > self._max_entries:
            self._records.popitem(last=False)

    def _evict(self) -> None:
        cutoff = self._clock() - self._ttl
        while self._records:
            _, (_, updated) = next(iter(self._records.items()))
            if updated >= cutoff:
                break
            self._records.popitem(last=False)
