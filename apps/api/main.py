"""API process entry point: wires dependencies and starts uvicorn.

With BROKER_URL set, the Broker worker runs in this process (ADR-001) and the
Agent answers real messages sent to AGENT_ID. Run one process per AGENT_ID.

Run from the repo root:  python apps/api/main.py
"""

from __future__ import annotations

import logging
import sys
from types import SimpleNamespace

import httpx
import uvicorn
from dotenv import load_dotenv

from flight_baggage_agent.application.orchestrators.baggage_assistant import BaggageAssistant
from flight_baggage_agent.application.ports.baggage import AGENT_ID
from flight_baggage_agent.application.ports.broker import BrokerClient
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.application.ports.token_provider import TokenProvider
from flight_baggage_agent.application.queries.health import HealthService
from flight_baggage_agent.infrastructure.auth import IdentityTokenProvider
from flight_baggage_agent.infrastructure.broker import HttpBrokerClient
from flight_baggage_agent.infrastructure.persistence import (
    InMemoryMessageStore,
    InMemorySessionStore,
)
from flight_baggage_agent.infrastructure.settings import Settings, load_settings
from flight_baggage_agent.interfaces.api.app import create_app
from flight_baggage_agent.interfaces.broker import BrokerWorker, WorkerThread
from flight_baggage_agent.interfaces.broker.assistant_handler import (
    AssistantHandler,
    service_unavailable_reply,
)
from flight_baggage_agent.interfaces.cli.assistant import build_assistant
from flight_baggage_agent.interfaces.cli.retrieval import agent_backend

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


def build_broker_client(
    settings: Settings, http: httpx.Client, token_provider: TokenProvider | None
) -> HttpBrokerClient:
    """HTTPS Broker: the JWT is required. Plain HTTP Broker: it is never sent."""
    secure = settings.broker_url.scheme == "https"
    if secure and token_provider is None:
        raise ValueError("an https BROKER_URL needs AGENT_SECRET_FILE to obtain a JWT")
    if not secure:
        logger.warning("BROKER_URL is plain http: no JWT is sent and messages are not "
                       "encrypted or authenticated; use test data only")
    return HttpBrokerClient(
        http=http,
        base_url=str(settings.broker_url),
        agent_id=settings.agent_id,
        user_agent=settings.http_user_agent,
        token_provider=token_provider if secure else None,
        timeout_seconds=settings.http_timeout_seconds,
    )


def build_worker(client: BrokerClient, assistant: BaggageAssistant) -> WorkerThread:
    if client.agent_id != AGENT_ID:
        # The handler ignores messages for any other ID, so none would be answered.
        raise ValueError(f"AGENT_ID must be {AGENT_ID} to answer Broker requests")
    return WorkerThread(BrokerWorker(
        client=client,
        handler=AssistantHandler(assistant, InMemorySessionStore()),
        store=InMemoryMessageStore(),
        error_reply=service_unavailable_reply,
    ))


def main() -> None:
    load_dotenv(override=False)  # LLM keys are read from the environment
    settings = load_settings()
    logging.basicConfig(level=settings.log_level)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per long poll otherwise
    health = HealthService()

    with httpx.Client(timeout=settings.http_timeout_seconds) as http:
        token_provider = build_token_provider(settings, http)
        if token_provider is None:
            logger.info("AGENT_SECRET_FILE not set: identity token provider disabled")
        else:
            health.register("identity", token_provider.is_ready)
            if not token_provider.is_ready():
                logger.warning("could not obtain identity token at startup; /health reports 503")

        worker = None
        if settings.broker_url is None:
            logger.info("BROKER_URL not set: Broker worker disabled")
        else:
            try:
                client = build_broker_client(settings, http, token_provider)
                assistant = build_assistant(
                    agent_backend(SimpleNamespace(backend="bm25", pipeline="parallel"))
                )
                worker = build_worker(client, assistant)
            except (ModelError, OSError, ValueError) as err:
                # Never report ready while requests could not be answered.
                sys.exit(f"Cannot start the Broker worker: {err}")

        app = create_app(
            agent_id=settings.agent_id,
            version=settings.agent_version,
            health=health,
            worker=worker,
        )
        uvicorn.run(
            app,
            host=settings.api_host,
            port=settings.api_port,
            log_level=settings.log_level.lower(),
        )


if __name__ == "__main__":
    main()
