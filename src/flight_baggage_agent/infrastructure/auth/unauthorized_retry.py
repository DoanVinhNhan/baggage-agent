"""Policy for an unexpected 401 from the Broker.

Auth guide (2026-12-01): on an unexpected 401 despite a fresh token, fetch a
new token exactly once and retry; if it still fails, stop and report.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Protocol, TypeVar

from flight_baggage_agent.application.ports.token_provider import AccessToken, TokenProvider

logger = logging.getLogger(__name__)


class _HasStatus(Protocol):
    status_code: int


R = TypeVar("R", bound=_HasStatus)


def call_with_token(provider: TokenProvider, send: Callable[[AccessToken], R]) -> R:
    response = send(provider.get_token())
    if response.status_code != 401:
        return response
    logger.warning("received 401 with cached token; refreshing token and retrying once")
    provider.invalidate()
    return send(provider.get_token())
