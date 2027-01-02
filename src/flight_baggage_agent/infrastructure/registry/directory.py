"""Read-only discovery of ONLINE agents at the Registry (GET /v1/agents).

Discovery needs no credential and never sends one. The answer, including a
failure, is kept for a few seconds because the assistant looks up its partners
several times per turn.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(frozen=True)
class OnlineAgent:
    agent_id: str
    capabilities: tuple[str, ...]


class RegistryDirectory:
    def __init__(
        self,
        *,
        http: httpx.Client,
        base_url: str,
        user_agent: str,
        timeout_seconds: float = 10.0,
        cache_seconds: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._http = http
        self._url = base_url.rstrip("/") + "/v1/agents"
        self._user_agent = user_agent
        self._timeout = timeout_seconds
        self._cache_seconds = cache_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._agents: tuple[OnlineAgent, ...] = ()
        self._error: str | None = None
        self._expires_at: float | None = None

    def online(self) -> tuple[OnlineAgent, ...]:
        """Raise ConnectionError when the Registry has no usable answer."""
        with self._lock:
            if self._expires_at is None or self._clock() >= self._expires_at:
                self._agents, self._error = self._fetch()
                self._expires_at = self._clock() + self._cache_seconds
            if self._error is not None:
                raise ConnectionError(self._error)
            return self._agents

    def _fetch(self) -> tuple[tuple[OnlineAgent, ...], str | None]:
        try:
            response = self._http.get(
                self._url,
                params={"active_only": "true"},
                headers={"User-Agent": self._user_agent},
                timeout=self._timeout,
                follow_redirects=False,
            )
        except httpx.HTTPError as err:
            return (), f"Registry: {type(err).__name__}"
        if response.status_code != 200:
            return (), f"Registry: HTTP {response.status_code}"
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, list):
            return (), "Registry: response is not a JSON array"
        return tuple(agent for card in body if (agent := _online_agent(card))), None


def _online_agent(card: Any) -> OnlineAgent | None:
    if not isinstance(card, dict) or card.get("status") != "ONLINE":
        return None
    agent_id, capabilities = card.get("agent_id"), card.get("capabilities")
    if (
        not isinstance(agent_id, str)
        or not isinstance(capabilities, list)
        or not all(isinstance(c, str) for c in capabilities)
    ):
        return None
    return OnlineAgent(agent_id, tuple(capabilities))
