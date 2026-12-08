"""API process entry point: wires dependencies and starts uvicorn.

Run from the repo root:  python apps/api/main.py
"""

from __future__ import annotations

import uvicorn

from flight_baggage_agent.application.queries.health import HealthService
from flight_baggage_agent.infrastructure.settings import load_settings
from flight_baggage_agent.interfaces.api.app import create_app


def main() -> None:
    settings = load_settings()
    health = HealthService()
    # Adapters (token provider, Broker worker, ...) register readiness checks here
    # as they are implemented.
    app = create_app(agent_id=settings.agent_id, version=settings.agent_version, health=health)
    uvicorn.run(
        app,
        host=settings.api_host,
        port=settings.api_port,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
