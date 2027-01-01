"""Readiness evaluation for the agent process.

Each dependency (config, Broker worker, token provider, ...) registers a cheap,
non-blocking check. The agent is ready only when every registered check passes.
The Registry Companion relies on this through the HTTP health endpoint.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

ReadinessCheck = Callable[[], bool]


@dataclass(frozen=True)
class HealthReport:
    ready: bool
    checks: dict[str, bool]


class HealthService:
    def __init__(self) -> None:
        self._checks: dict[str, ReadinessCheck] = {}

    def register(self, name: str, check: ReadinessCheck) -> None:
        if name in self._checks:
            raise ValueError(f"readiness check already registered: {name}")
        self._checks[name] = check

    def evaluate(self) -> HealthReport:
        results: dict[str, bool] = {}
        for name, check in self._checks.items():
            try:
                results[name] = bool(check())
            except Exception:
                # A failing check means "not ready"; the error detail is not
                # exposed because it may contain sensitive information.
                results[name] = False
        return HealthReport(ready=all(results.values()), checks=results)
