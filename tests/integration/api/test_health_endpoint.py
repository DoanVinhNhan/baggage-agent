from fastapi.testclient import TestClient

from flight_baggage_agent.application.queries.health import HealthService
from flight_baggage_agent.interfaces.api.app import create_app


def client_for(health: HealthService) -> TestClient:
    return TestClient(create_app(agent_id="team_2_baggage", version="1.0", health=health))


def test_health_returns_200_when_ready():
    health = HealthService()
    health.register("config", lambda: True)

    response = client_for(health).get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "agent_id": "team_2_baggage",
        "version": "1.0",
        "checks": {"config": "ok"},
    }


def test_health_returns_503_when_not_ready():
    health = HealthService()
    health.register("broker", lambda: False)

    response = client_for(health).get("/health")

    assert response.status_code == 503
    assert response.json()["status"] == "unavailable"
    assert response.json()["checks"] == {"broker": "fail"}


def test_health_does_not_leak_check_errors():
    def broken() -> bool:
        raise RuntimeError("Authorization: Bearer abc.def.ghi")

    health = HealthService()
    health.register("auth", broken)

    response = client_for(health).get("/health")

    assert response.status_code == 503
    assert "Bearer" not in response.text
    assert "abc.def.ghi" not in response.text


def test_health_needs_no_authorization_header():
    response = client_for(HealthService()).get("/health")
    assert response.status_code == 200
