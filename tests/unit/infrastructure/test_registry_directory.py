import httpx
import pytest

from flight_baggage_agent.infrastructure.registry import OnlineAgent, RegistryDirectory


class Registry:
    def __init__(self, *answers):
        self.answers, self.requests, self.now = list(answers), [], 0.0
        self.directory = RegistryDirectory(
            http=httpx.Client(transport=httpx.MockTransport(self.serve)),
            base_url="https://registry.test/", user_agent="baggage-test",
            cache_seconds=10, clock=lambda: self.now)

    def serve(self, request):
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def card(agent_id="team_13_weather_agent", status="ONLINE", **fields):
    return {"agent_id": agent_id, "status": status, "capabilities": ["forecast"], **fields}


def test_lists_only_online_agents_without_credentials():
    registry = Registry(httpx.Response(200, json=[
        card(), card("late", "SUSPECT"), card("gone", "UNREACHABLE")]))
    assert registry.directory.online() == (OnlineAgent("team_13_weather_agent", ("forecast",)),)
    request, = registry.requests
    assert str(request.url) == "https://registry.test/v1/agents?active_only=true"
    assert request.headers["User-Agent"] == "baggage-test"
    assert "Authorization" not in request.headers


def test_malformed_cards_are_skipped():
    registry = Registry(httpx.Response(200, json=[
        "x", {"status": "ONLINE"}, card(capabilities="forecast"), card(capabilities=[1]), card("ok")]))
    assert [a.agent_id for a in registry.directory.online()] == ["ok"]


def test_list_is_cached_then_refreshed():
    registry = Registry(httpx.Response(200, json=[card()]), httpx.Response(200, json=[]))
    assert registry.directory.online() and registry.directory.online()
    assert len(registry.requests) == 1
    registry.now = 10
    assert registry.directory.online() == ()


@pytest.mark.parametrize("answer", [
    httpx.ConnectError("down"), httpx.Response(503), httpx.Response(302),
    httpx.Response(200, text="<html>"), httpx.Response(200, json={"detail": "x"}),
])
def test_failure_is_an_os_error_and_is_cached_too(answer):
    registry = Registry(answer, httpx.Response(200, json=[card()]))
    for _ in range(2):
        with pytest.raises(OSError):
            registry.directory.online()
    assert len(registry.requests) == 1  # a dead Registry must not slow every model step
    registry.now = 10
    assert registry.directory.online()
