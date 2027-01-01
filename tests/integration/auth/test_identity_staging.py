"""Opt-in test against the real Identity staging server.

Skipped unless RUN_STAGING_TESTS=1 and AGENT_SECRET_FILE points to a real
client secret file (outside the repo). Prints nothing secret.

    $env:RUN_STAGING_TESTS = "1"; .\\.venv\\Scripts\\python.exe -m pytest tests/integration/auth
"""

import base64
import json
import os

import httpx
import pytest

from flight_baggage_agent.infrastructure.auth import IdentityTokenProvider
from flight_baggage_agent.infrastructure.settings import load_settings

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_STAGING_TESTS") != "1", reason="set RUN_STAGING_TESTS=1 to run"
)


def test_obtains_token_for_own_agent_id():
    settings = load_settings()
    if settings.agent_secret_file is None:
        pytest.skip("AGENT_SECRET_FILE not configured")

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
        token = provider.get_token()

    payload = token.value.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    assert claims["sub"] == settings.agent_id
    assert claims["aud"] == settings.identity_resource
    assert set(settings.identity_scope.split()) <= set(token.scope.split())
