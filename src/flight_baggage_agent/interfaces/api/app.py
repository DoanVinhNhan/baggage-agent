"""FastAPI application factory.

Takes plain values instead of the infrastructure Settings object so that
interfaces depend only on application, per source-structure.md.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool

from flight_baggage_agent.application.queries.health import HealthService
from flight_baggage_agent.interfaces.api.health import build_health_router
from flight_baggage_agent.interfaces.broker import WorkerThread


def create_app(
    *, agent_id: str, version: str, health: HealthService, worker: WorkerThread | None = None
) -> FastAPI:
    """With ``worker``, the Broker worker runs for as long as the API does and
    /health includes the ``broker_worker`` check (ADR-001)."""
    if worker is not None:
        health.register("broker_worker", worker.is_ready)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if worker is None:
            yield
            return
        worker.start()
        try:
            yield
        finally:
            await run_in_threadpool(worker.stop)

    app = FastAPI(title="Flight Baggage Agent", version=version, lifespan=lifespan)
    app.include_router(build_health_router(health, agent_id=agent_id, version=version))
    return app
