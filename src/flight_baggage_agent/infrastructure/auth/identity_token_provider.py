"""Identity client: exchanges agent_id + client_secret for a Broker JWT.

Follows "Hướng dẫn tích hợp Auth cho Các nhóm Agent" (2026-12-01):
- POST {identity}/oauth/token, HTTP Basic(agent_id, client_secret),
  form: grant_type=client_credentials, resource, scope.
- Token lives ~300 s; keep it in RAM and refresh ~30 s before expiry.
- Never call /oauth/token before every Broker request.

Security rules enforced here:
- HTTPS only; redirects are never followed (Authorization must not leak).
- Token, secret and Authorization header never appear in logs, errors or repr.
- An explicit User-Agent is always sent: Identity sits behind Cloudflare,
  which answers 403 (no JSON body) to Python's default urllib User-Agent.
"""

from __future__ import annotations

import base64
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

import httpx

from flight_baggage_agent.application.ports.token_provider import (
    AccessToken,
    InvalidClientError,
    TokenConfigError,
    TokenError,
    TransientTokenError,
)

logger = logging.getLogger(__name__)


class IdentityTokenProvider:
    def __init__(
        self,
        *,
        http: httpx.Client,
        identity_url: str,
        agent_id: str,
        client_secret: str,
        resource: str,
        scope: str,
        user_agent: str,
        refresh_margin: float = 30.0,
        max_attempts: int = 3,
        backoff: float = 0.5,
        failure_cooldown: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not identity_url.startswith("https://"):
            raise ValueError("identity_url must use https")
        if not client_secret:
            raise ValueError("client secret is empty")
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")

        self._http = http
        self._token_url = identity_url.rstrip("/") + "/oauth/token"
        self._agent_id = agent_id
        # RFC 6749 2.3.1: form-encode client_id and secret before Basic encoding.
        credentials = f"{quote(agent_id, safe='')}:{quote(client_secret, safe='')}"
        self._basic_auth = "Basic " + base64.b64encode(credentials.encode()).decode()
        self._form = {
            "grant_type": "client_credentials",
            "resource": resource,
            "scope": scope,
        }
        self._requested_scopes = set(scope.split())
        self._user_agent = user_agent
        self._refresh_margin = refresh_margin
        self._max_attempts = max_attempts
        self._backoff = backoff
        self._failure_cooldown = failure_cooldown
        self._clock = clock
        self._sleep = sleep

        self._lock = threading.Lock()
        self._token: AccessToken | None = None
        self._refresh_at = 0.0

    @classmethod
    def from_secret_file(cls, secret_file: Path, **kwargs: object) -> IdentityTokenProvider:
        secret = Path(secret_file).read_text(encoding="utf-8").strip()
        if not secret:
            raise ValueError(f"client secret file is empty: {secret_file}")
        return cls(client_secret=secret, **kwargs)  # type: ignore[arg-type]

    def __repr__(self) -> str:
        return f"IdentityTokenProvider(agent_id={self._agent_id!r}, token_url={self._token_url!r})"

    # -- TokenProvider -----------------------------------------------------

    def get_token(self) -> AccessToken:
        with self._lock:
            now = self._clock()
            current = self._token
            if current is not None and now < self._refresh_at:
                return current
            try:
                return self._store(self._fetch())
            except TokenError as err:
                if current is not None and now < current.expires_at:
                    logger.warning(
                        "identity token refresh failed, keeping current token until expiry: %s", err
                    )
                    # Back off before the next refresh attempt instead of
                    # hitting Identity on every call.
                    self._refresh_at = min(now + self._failure_cooldown, current.expires_at)
                    return current
                raise

    def invalidate(self) -> None:
        with self._lock:
            self._token = None
            self._refresh_at = 0.0

    # -- readiness -----------------------------------------------------------

    def is_ready(self) -> bool:
        try:
            self.get_token()
        except TokenError:
            return False
        return True

    # -- internals -----------------------------------------------------------

    def _store(self, token: AccessToken) -> AccessToken:
        lifetime = token.expires_at - self._clock()
        # Short-lived tokens: refresh at half-life rather than never caching.
        margin = min(self._refresh_margin, lifetime / 2)
        self._token = token
        self._refresh_at = token.expires_at - margin
        return token

    def _fetch(self) -> AccessToken:
        last_error: TransientTokenError | None = None
        for attempt in range(1, self._max_attempts + 1):
            try:
                return self._request_once()
            except TransientTokenError as err:
                last_error = err
                logger.warning(
                    "identity token request failed (attempt %d/%d): %s",
                    attempt,
                    self._max_attempts,
                    err,
                )
                if attempt < self._max_attempts:
                    self._sleep(self._backoff * 2 ** (attempt - 1))
        assert last_error is not None
        raise last_error

    def _request_once(self) -> AccessToken:
        started = self._clock()
        try:
            response = self._http.post(
                self._token_url,
                data=self._form,
                headers={
                    "Authorization": self._basic_auth,
                    "User-Agent": self._user_agent,
                    "Accept": "application/json",
                },
                follow_redirects=False,
            )
        except httpx.TransportError as err:
            # "from None": do not chain the original exception, which carries
            # the request object (and therefore the Authorization header).
            raise TransientTokenError(f"network error: {type(err).__name__}") from None

        status = response.status_code
        if status == 200:
            return self._parse(response, started)
        if 300 <= status < 400:
            raise TokenConfigError(f"HTTP {status}: unexpected redirect, not followed")

        error_code = _oauth_error_code(response)
        if status == 401 or error_code == "invalid_client":
            raise InvalidClientError(
                f"HTTP {status} invalid_client: check AGENT_ID and the identity client secret"
            )
        if status == 429 or status >= 500:
            raise TransientTokenError(f"HTTP {status}")
        if status == 403 and error_code is None:
            raise TokenConfigError(
                "HTTP 403 without OAuth error body: request probably blocked by the WAF "
                "(check User-Agent)"
            )
        detail = f" {error_code}" if error_code else ""
        raise TokenConfigError(f"HTTP {status}{detail}")

    def _parse(self, response: httpx.Response, started: float) -> AccessToken:
        try:
            body = response.json()
        except ValueError:
            raise TokenConfigError("token response is not JSON") from None
        if not isinstance(body, dict):
            raise TokenConfigError("token response is not a JSON object")

        value = body.get("access_token")
        token_type = body.get("token_type")
        expires_in = body.get("expires_in")
        if not isinstance(value, str) or not value:
            raise TokenConfigError("token response has no access_token")
        if not isinstance(token_type, str) or token_type.lower() != "bearer":
            raise TokenConfigError("token response token_type is not Bearer")
        if isinstance(expires_in, bool) or not isinstance(expires_in, (int, float)) or expires_in <= 0:
            raise TokenConfigError("token response has invalid expires_in")

        granted = body.get("scope") if isinstance(body.get("scope"), str) else ""
        missing = self._requested_scopes - set(granted.split()) if granted else set()
        if missing:
            logger.warning("identity token is missing requested scopes: %s", " ".join(sorted(missing)))
        logger.info("identity token refreshed (expires_in=%s, scope=%s)", expires_in, granted)

        # Expiry counted from when the request started: conservative.
        return AccessToken(value=value, expires_at=started + float(expires_in), scope=granted)


def _oauth_error_code(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    if isinstance(body, dict) and isinstance(body.get("error"), str):
        return body["error"]
    return None
