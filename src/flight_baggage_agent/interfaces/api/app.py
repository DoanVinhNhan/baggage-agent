"""FastAPI application factory.

Takes plain values instead of the infrastructure Settings object so that
interfaces depend only on application, per source-structure.md.
"""

from __future__ import annotations

from fastapi import FastAPI

from flight_baggage_agent.application.queries.health import HealthService
from flight_baggage_agent.interfaces.api.health import build_health_router


def create_app(*, agent_id: str, version: str, health: HealthService) -> FastAPI:
    app = FastAPI(title="Flight Baggage Agent", version=version)
    app.include_router(build_health_router(health, agent_id=agent_id, version=version))
    return app
