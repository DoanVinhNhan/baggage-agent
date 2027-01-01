import pytest

from flight_baggage_agent.application.queries.health import HealthService


def test_ready_when_no_checks_registered():
    report = HealthService().evaluate()
    assert report.ready is True
    assert report.checks == {}


def test_ready_only_when_all_checks_pass():
    health = HealthService()
    health.register("config", lambda: True)
    health.register("broker", lambda: False)

    report = health.evaluate()

    assert report.ready is False
    assert report.checks == {"config": True, "broker": False}


def test_raising_check_counts_as_not_ready():
    def broken() -> bool:
        raise RuntimeError("token=secret-value")

    health = HealthService()
    health.register("auth", broken)

    report = health.evaluate()

    assert report.ready is False
    assert report.checks == {"auth": False}


def test_duplicate_check_name_rejected():
    health = HealthService()
    health.register("config", lambda: True)
    with pytest.raises(ValueError):
        health.register("config", lambda: True)
