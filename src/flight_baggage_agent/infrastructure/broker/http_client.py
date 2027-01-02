"""HTTP adapter for the shared Broker (swagger.yaml 1.2.0, Broker Pull).

Two modes:

- No token provider: for the running Broker, which is plain HTTP and does not
  check tokens yet. Anyone can then act as any agent_id, so use test data only.
- Token provider: every call carries the Identity JWT. Only allowed over HTTPS;
  an unexpected 401 refreshes the token once (``call_with_token``).

Errors carry the HTTP status and the Broker's own reason, never the token or
the payload.
"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import quote

import httpx

from flight_baggage_agent.application.ports.broker import (
    AckStatus,
    BrokerError,
    BrokerForbiddenError,
    BrokerRejectedError,
    BrokerUnauthorizedError,
    BrokerUnavailableError,
    Envelope,
    InvalidEnvelopeError,
    MessageConflictError,
    RecipientNotFoundError,
    SendResult,
    UnknownMessageError,
)
from flight_baggage_agent.application.ports.token_provider import (
    AccessToken,
    TokenError,
    TokenProvider,
    TransientTokenError,
)
from flight_baggage_agent.infrastructure.auth import call_with_token

logger = logging.getLogger(__name__)

_COMMON_ERRORS: dict[int, type[BrokerError]] = {
    401: BrokerUnauthorizedError,
    403: BrokerForbiddenError,
    408: BrokerUnavailableError,
    429: BrokerUnavailableError,
}


class HttpBrokerClient:
    def __init__(
        self,
        *,
        http: httpx.Client,
        base_url: str,
        agent_id: str,
        user_agent: str,
        token_provider: TokenProvider | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        if token_provider is not None and not base_url.startswith("https://"):
            raise ValueError("a token may only be sent to an https Broker URL")
        self._http = http
        self._base_url = base_url.rstrip("/")
        self._agent_id = agent_id
        self._user_agent = user_agent
        self._token_provider = token_provider
        self._timeout = timeout_seconds

    @property
    def agent_id(self) -> str:
        return self._agent_id

    def send(self, envelope: Envelope) -> SendResult:
        response = self._request(
            "POST",
            "/send",
            {404: RecipientNotFoundError, 409: MessageConflictError},
            json=envelope.to_wire(),
            headers={"X-Trace-Id": _trace_header(envelope)},
        )
        body = _json(response)
        body = body if isinstance(body, dict) else {}
        return SendResult(
            message_id=envelope.message_id,
            duplicate=body.get("duplicate") is True,
            trace_id=body.get("trace_id") or envelope.trace_id,
        )

    def receive(self, *, wait_seconds: int = 20, limit: int = 10) -> list[Envelope]:
        response = self._request(
            "GET",
            "/receive",
            # A proxy can answer 404 while the Broker restarts.
            {404: BrokerUnavailableError},
            params={"agent_id": self._agent_id, "wait": wait_seconds, "limit": limit},
            timeout=httpx.Timeout(self._timeout, read=wait_seconds + self._timeout),
        )
        body = _json(response)
        if not isinstance(body, list):
            raise BrokerUnavailableError("receive: response is not a JSON array")
        envelopes = []
        for item in body:
            try:
                envelopes.append(Envelope.from_wire(item))
            except InvalidEnvelopeError as err:
                # Not ACKed: it was not processed. Do not log its content.
                message_id = item.get("message_id") if isinstance(item, dict) else None
                logger.warning("ignoring malformed message %r: %s", message_id, err)
        return envelopes

    def ack(self, message_id: str, status: AckStatus = "success") -> None:
        self._request(
            "POST",
            f"/messages/{quote(message_id, safe='')}/ack",
            {404: UnknownMessageError},
            json={"agent_id": self._agent_id, "status": status},
        )

    def _request(
        self,
        method: str,
        path: str,
        errors: dict[int, type[BrokerError]],
        *,
        headers: dict[str, str] | None = None,
        timeout: httpx.Timeout | float | None = None,
        **options: Any,
    ) -> httpx.Response:
        operation = f"{method} {path.split('/')[1]}"

        def call(token: AccessToken | None = None) -> httpx.Response:
            return self._http.request(
                method,
                self._base_url + path,
                headers={
                    "User-Agent": self._user_agent,
                    **(headers or {}),
                    **(token.authorization_header() if token else {}),
                },
                timeout=timeout or self._timeout,
                follow_redirects=False,
                **options,
            )

        try:
            if self._token_provider is None:
                response = call()
            else:
                response = call_with_token(self._token_provider, call)
        except httpx.HTTPError as err:
            raise BrokerUnavailableError(f"{operation}: {type(err).__name__}") from None
        except TransientTokenError as err:
            raise BrokerUnavailableError(f"{operation}: no token: {err}") from None
        except TokenError as err:
            raise BrokerUnauthorizedError(f"{operation}: no token: {err}") from None

        status = response.status_code
        if 200 <= status < 300:
            return response
        fallback = BrokerUnavailableError if status >= 500 else BrokerRejectedError
        error = errors.get(status) or _COMMON_ERRORS.get(status) or fallback
        raise error(f"{operation}: HTTP {status}{_reason(response)}")


def _trace_header(envelope: Envelope) -> str:
    # A peer chooses the trace_id we echo; it must be safe as a header value.
    trace_id = envelope.trace_id or ""
    return trace_id if re.fullmatch(r"[!-~]{1,200}", trace_id) else envelope.message_id


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _reason(response: httpx.Response) -> str:
    body = _json(response)
    message = body.get("message") if isinstance(body, dict) else None
    return f" ({message[:200]!r})" if isinstance(message, str) and message else ""
