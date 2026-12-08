"""Health endpoint used by the Registry Companion.

Returns 200 when the agent is ready and 503 otherwise. No JWT required; the
body carries only public card data and per-check pass/fail flags.
"""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from flight_baggage_agent.application.queries.health import HealthService


def build_health_router(health: HealthService, *, agent_id: str, version: str) -> APIRouter:
    router = APIRouter(tags=["health"])

    @router.get("/health")
    def get_health(response: Response) -> dict[str, object]:
        report = health.evaluate()
        if not report.ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "ok" if report.ready else "unavailable",
            "agent_id": agent_id,
            "version": version,
            "checks": {name: "ok" if passed else "fail" for name, passed in report.checks.items()},
        }

    return router
