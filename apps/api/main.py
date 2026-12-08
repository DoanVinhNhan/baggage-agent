"""API process entry point: wires dependencies and starts uvicorn.

Run from the repo root:  python apps/api/main.py
"""

from __future__ import annotations

import logging

import httpx
import uvicorn

from flight_baggage_agent.application.queries.health import HealthService
from flight_baggage_agent.infrastructure.auth import IdentityTokenProvider
from flight_baggage_agent.infrastructure.settings import Settings, load_settings
from flight_baggage_agent.interfaces.api.app import create_app

logger = logging.getLogger("apps.api")


def build_token_provider(settings: Settings, http: httpx.Client) -> IdentityTokenProvider | None:
    if settings.agent_secret_file is None:
        return None
    return IdentityTokenProvider.from_secret_file(
        settings.agent_secret_file,
        http=http,
        identity_url=str(settings.identity_url),
        agent_id=settings.agent_id,
        resource=settings.identity_resource,
        scope=settings.identity_scope,
        user_agent=settings.http_user_agent,
    )


def main() -> None:
    settings = load_settings()
    logging.basicConfig(level=settings.log_level)
    health = HealthService()

    with httpx.Client(timeout=settings.http_timeout_seconds) as http:
        token_provider = build_token_provider(settings, http)
        if token_provider is None:
            logger.info("AGENT_SECRET_FILE not set: identity token provider disabled")
        else:
            health.register("identity", token_provider.is_ready)
            if not token_provider.is_ready():
                logger.warning("could not obtain identity token at startup; /health reports 503")

        app = create_app(agent_id=settings.agent_id, version=settings.agent_version, health=health)
        uvicorn.run(
            app,
            host=settings.api_host,
            port=settings.api_port,
            log_level=settings.log_level.lower(),
        )


if __name__ == "__main__":
    main()
