"""Check that this machine can obtain a Broker JWT from Identity.

Prints only non-secret facts: token type, lifetime, scope and JWT claims
(iss, sub, aud, scope, exp). Never prints the token or the client secret.

Run from the repo root (requires AGENT_ID and AGENT_SECRET_FILE in .env):
    python scripts/dev/check_identity.py
"""

from __future__ import annotations

import base64
import json
import sys
import time

import httpx

from flight_baggage_agent.application.ports.token_provider import TokenError
from flight_baggage_agent.infrastructure.auth import IdentityTokenProvider
from flight_baggage_agent.infrastructure.settings import load_settings


def jwt_claims(token: str) -> dict[str, object]:
    parts = token.split(".")
    if len(parts) != 3:
        return {}
    payload = parts[1] + "=" * (-len(parts[1]) % 4)
    claims = json.loads(base64.urlsafe_b64decode(payload))
    return {key: claims.get(key) for key in ("iss", "sub", "aud", "scope", "exp")}


def main() -> int:
    settings = load_settings()
    if settings.agent_secret_file is None:
        print("AGENT_SECRET_FILE is not set in .env", file=sys.stderr)
        return 2

    with httpx.Client(timeout=settings.http_timeout_seconds) as http:
        provider = IdentityTokenProvider.from_secret_file(
            settings.agent_secret_file,
            http=http,
            identity_url=str(settings.identity_url),
            agent_id=settings.agent_id,
            resource=settings.identity_resource,
            scope=settings.identity_scope,
            user_agent=settings.http_user_agent,
        )
        try:
            token = provider.get_token()
        except TokenError as err:
            print(f"FAILED: {type(err).__name__}: {err}", file=sys.stderr)
            return 1

    claims = jwt_claims(token.value)
    exp = claims.get("exp")
    seconds_left = int(exp - time.time()) if isinstance(exp, (int, float)) else None
    print("OK: obtained Bearer token")
    print(f"  scope        : {token.scope}")
    print(f"  claims       : {json.dumps(claims, ensure_ascii=False)}")
    print(f"  seconds_left : {seconds_left}")

    ok = claims.get("sub") == settings.agent_id and claims.get("aud") == settings.identity_resource
    if not ok:
        print("WARNING: sub/aud do not match AGENT_ID / IDENTITY_RESOURCE", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
