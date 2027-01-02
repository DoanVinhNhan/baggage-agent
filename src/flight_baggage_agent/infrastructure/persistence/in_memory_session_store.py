"""In-memory conversation sessions, keyed by (sender, conversation_id).

Sessions idle longer than the TTL are dropped, and the least recently used one
is dropped when the store is full. All sessions are lost on restart: a peer's
next turn then starts a new session.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable

from flight_baggage_agent.application.orchestrators.baggage_assistant import AssistantSession


class InMemorySessionStore:
    def __init__(
        self,
        *,
        ttl_seconds: float = 2 * 3600,
        max_entries: int = 1000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        # key -> (session, last_use); ordered least recently used first
        self._sessions: OrderedDict[tuple[str, str], tuple[AssistantSession, float]] = OrderedDict()

    def get(self, sender: str, conversation_id: str) -> AssistantSession:
        key = (sender, conversation_id)
        with self._lock:
            now = self._clock()
            while self._sessions:
                oldest, (_, last_use) = next(iter(self._sessions.items()))
                if now - last_use <= self._ttl:
                    break
                del self._sessions[oldest]
            session = self._sessions[key][0] if key in self._sessions else AssistantSession()
            self._sessions[key] = (session, now)
            self._sessions.move_to_end(key)
            while len(self._sessions) > self._max_entries:
                self._sessions.popitem(last=False)
            return session
