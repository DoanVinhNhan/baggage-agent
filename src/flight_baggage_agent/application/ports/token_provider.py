"""Port for obtaining the agent's JWT access token (used to call the Broker).

Implementations keep the token in memory only and refresh it before expiry.
The token value must never be logged, persisted or included in repr().
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class AccessToken:
    value: str = field(repr=False)
    expires_at: float  # monotonic clock seconds
    scope: str = ""

    def authorization_header(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.value}"}


class TokenError(Exception):
    """Base error for token acquisition. Messages never contain secrets."""


class InvalidClientError(TokenError):
    """Identity rejected agent_id / client_secret. Not retryable: fix the secret."""


class TokenConfigError(TokenError):
    """Wrong resource/scope, unexpected redirect or malformed response. Not retryable."""


class TransientTokenError(TokenError):
    """Network failure, timeout, 429 or 5xx. Safe to retry later."""


class TokenProvider(Protocol):
    def get_token(self) -> AccessToken:
        """Return a valid token, fetching or refreshing it when needed."""
        ...

    def invalidate(self) -> None:
        """Drop the cached token so the next get_token() fetches a new one."""
        ...
