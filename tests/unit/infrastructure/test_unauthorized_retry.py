from dataclasses import dataclass

from flight_baggage_agent.application.ports.token_provider import AccessToken
from flight_baggage_agent.infrastructure.auth import call_with_token


@dataclass
class FakeResponse:
    status_code: int


class FakeProvider:
    def __init__(self) -> None:
        self.generation = 1
        self.invalidations = 0

    def get_token(self) -> AccessToken:
        return AccessToken(value=f"token-{self.generation}", expires_at=1e9)

    def invalidate(self) -> None:
        self.invalidations += 1
        self.generation += 1


def test_success_does_not_refresh():
    provider = FakeProvider()
    used: list[str] = []

    response = call_with_token(provider, lambda t: used.append(t.value) or FakeResponse(202))

    assert response.status_code == 202
    assert used == ["token-1"]
    assert provider.invalidations == 0


def test_401_refreshes_once_and_retries():
    provider = FakeProvider()
    statuses = iter([401, 202])
    used: list[str] = []

    response = call_with_token(
        provider, lambda t: used.append(t.value) or FakeResponse(next(statuses))
    )

    assert response.status_code == 202
    assert used == ["token-1", "token-2"]
    assert provider.invalidations == 1


def test_second_401_is_returned_without_more_retries():
    provider = FakeProvider()
    calls: list[str] = []

    response = call_with_token(provider, lambda t: calls.append(t.value) or FakeResponse(401))

    assert response.status_code == 401
    assert len(calls) == 2
    assert provider.invalidations == 1


def test_403_is_not_retried():
    provider = FakeProvider()
    calls: list[str] = []

    response = call_with_token(provider, lambda t: calls.append(t.value) or FakeResponse(403))

    assert response.status_code == 403
    assert len(calls) == 1
    assert provider.invalidations == 0
