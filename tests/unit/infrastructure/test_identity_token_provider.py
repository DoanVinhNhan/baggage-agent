import base64
import logging
from urllib.parse import parse_qs

import httpx
import pytest

from flight_baggage_agent.application.ports.token_provider import (
    InvalidClientError,
    TokenConfigError,
    TransientTokenError,
)
from flight_baggage_agent.infrastructure.auth import IdentityTokenProvider

AGENT_ID = "team_2_baggage"
SECRET = "test-secret-value-xyz"
IDENTITY = "https://identity.example.test"
SCOPE = "broker:send broker:receive broker:ack"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class IdentityStub:
    """Scripted Identity server. Each item is a Response or an exception to raise."""

    def __init__(self, *script):
        self.script = list(script)
        self.requests: list[httpx.Request] = []
        self.issued = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.script.pop(0) if self.script else ok()
        if isinstance(item, Exception):
            raise item
        if item == "token":
            item = ok()
        return item


def ok(token: str | None = None, expires_in: int = 300, scope: str = SCOPE) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "access_token": token or "header.payload.signature",
            "token_type": "Bearer",
            "expires_in": expires_in,
            "scope": scope,
        },
    )


def oauth_error(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error": code})


def make(stub: IdentityStub, clock: FakeClock | None = None, **kwargs) -> IdentityTokenProvider:
    sleeps: list[float] = []
    provider = IdentityTokenProvider(
        http=httpx.Client(transport=httpx.MockTransport(stub)),
        identity_url=IDENTITY,
        agent_id=AGENT_ID,
        client_secret=SECRET,
        resource="urn:mi4304:staging:broker",
        scope=SCOPE,
        user_agent="flight-baggage-agent/test",
        clock=clock or FakeClock(),
        sleep=sleeps.append,
        **kwargs,
    )
    provider.sleeps = sleeps  # type: ignore[attr-defined]
    return provider


# -- request format ---------------------------------------------------------


def test_request_matches_identity_contract():
    stub = IdentityStub(ok())
    make(stub).get_token()

    (request,) = stub.requests
    assert request.method == "POST"
    assert str(request.url) == f"{IDENTITY}/oauth/token"
    assert request.headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert request.headers["User-Agent"] == "flight-baggage-agent/test"

    scheme, encoded = request.headers["Authorization"].split(" ", 1)
    assert scheme == "Basic"
    assert base64.b64decode(encoded).decode() == f"{AGENT_ID}:{SECRET}"

    form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
    assert form == {
        "grant_type": "client_credentials",
        "resource": "urn:mi4304:staging:broker",
        "scope": SCOPE,
    }


def test_token_exposes_bearer_header():
    token = make(IdentityStub(ok("abc.def.ghi"))).get_token()
    assert token.authorization_header() == {"Authorization": "Bearer abc.def.ghi"}
    assert token.scope == SCOPE


# -- caching and refresh ----------------------------------------------------


def test_token_is_cached_between_calls():
    stub = IdentityStub(ok("t1"), ok("t2"))
    provider = make(stub)

    assert provider.get_token().value == "t1"
    assert provider.get_token().value == "t1"
    assert len(stub.requests) == 1


def test_no_refresh_before_margin():
    clock = FakeClock()
    stub = IdentityStub(ok("t1"), ok("t2"))
    provider = make(stub, clock)
    provider.get_token()

    clock.now += 269
    assert provider.get_token().value == "t1"
    assert len(stub.requests) == 1


def test_refresh_30_seconds_before_expiry():
    clock = FakeClock()
    stub = IdentityStub(ok("t1"), ok("t2"))
    provider = make(stub, clock)
    provider.get_token()

    clock.now += 270
    assert provider.get_token().value == "t2"
    assert len(stub.requests) == 2


def test_short_lived_token_refreshes_at_half_life():
    clock = FakeClock()
    stub = IdentityStub(ok("t1", expires_in=40), ok("t2"))
    provider = make(stub, clock)
    provider.get_token()

    clock.now += 19
    assert provider.get_token().value == "t1"
    clock.now += 1
    assert provider.get_token().value == "t2"


def test_invalidate_forces_new_token():
    stub = IdentityStub(ok("t1"), ok("t2"))
    provider = make(stub)
    provider.get_token()

    provider.invalidate()

    assert provider.get_token().value == "t2"


# -- errors -----------------------------------------------------------------


def test_invalid_client_is_not_retried():
    stub = IdentityStub(oauth_error(401, "invalid_client"))
    provider = make(stub)

    with pytest.raises(InvalidClientError):
        provider.get_token()
    assert len(stub.requests) == 1


@pytest.mark.parametrize("code", ["invalid_scope", "invalid_target"])
def test_invalid_scope_or_target_is_config_error(code):
    stub = IdentityStub(oauth_error(400, code))
    with pytest.raises(TokenConfigError, match=code):
        make(stub).get_token()
    assert len(stub.requests) == 1


def test_waf_403_without_json_is_reported_clearly():
    stub = IdentityStub(httpx.Response(403, text="<html>blocked</html>"))
    with pytest.raises(TokenConfigError, match="User-Agent"):
        make(stub).get_token()


def test_transient_errors_are_retried_then_succeed():
    stub = IdentityStub(
        httpx.Response(503),
        httpx.ConnectError("boom"),
        ok("t1"),
    )
    provider = make(stub)

    assert provider.get_token().value == "t1"
    assert len(stub.requests) == 3
    assert provider.sleeps == [0.5, 1.0]


def test_transient_errors_stop_after_max_attempts():
    stub = IdentityStub(httpx.Response(502), httpx.ReadTimeout("slow"), httpx.Response(429))
    provider = make(stub)

    with pytest.raises(TransientTokenError):
        provider.get_token()
    assert len(stub.requests) == 3


def test_redirect_is_not_followed():
    stub = IdentityStub(httpx.Response(302, headers={"Location": "https://evil.example/token"}))
    with pytest.raises(TokenConfigError, match="redirect"):
        make(stub).get_token()
    assert len(stub.requests) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"token_type": "Bearer", "expires_in": 300},
        {"access_token": "x", "token_type": "mac", "expires_in": 300},
        {"access_token": "x", "token_type": "Bearer", "expires_in": 0},
        {"access_token": "x", "token_type": "Bearer", "expires_in": True},
    ],
)
def test_malformed_token_response_rejected(body):
    stub = IdentityStub(httpx.Response(200, json=body))
    with pytest.raises(TokenConfigError):
        make(stub).get_token()


def test_failed_refresh_keeps_valid_token_with_cooldown():
    clock = FakeClock()
    stub = IdentityStub(ok("t1"), httpx.Response(503), httpx.Response(503), httpx.Response(503))
    provider = make(stub, clock, max_attempts=1)
    provider.get_token()

    clock.now += 280  # inside refresh window, token still valid until +300
    assert provider.get_token().value == "t1"
    requests_after_failure = len(stub.requests)

    clock.now += 2  # within 5 s cooldown: no new request
    assert provider.get_token().value == "t1"
    assert len(stub.requests) == requests_after_failure


def test_failed_refresh_after_expiry_raises():
    clock = FakeClock()
    stub = IdentityStub(ok("t1"), httpx.Response(503))
    provider = make(stub, clock, max_attempts=1)
    provider.get_token()

    clock.now += 301
    with pytest.raises(TransientTokenError):
        provider.get_token()


def test_is_ready_reflects_token_availability():
    assert make(IdentityStub(ok())).is_ready() is True
    assert make(IdentityStub(oauth_error(401, "invalid_client"))).is_ready() is False


# -- construction and secrets ---------------------------------------------


def test_plain_http_identity_url_rejected():
    with pytest.raises(ValueError, match="https"):
        IdentityTokenProvider(
            http=httpx.Client(),
            identity_url="http://identity.example.test",
            agent_id=AGENT_ID,
            client_secret=SECRET,
            resource="r",
            scope=SCOPE,
            user_agent="ua",
        )


def test_secret_loaded_from_file_and_stripped(tmp_path):
    secret_file = tmp_path / "agent.identity-secret"
    secret_file.write_text(f"{SECRET}\n", encoding="utf-8")
    stub = IdentityStub(ok())

    provider = IdentityTokenProvider.from_secret_file(
        secret_file,
        http=httpx.Client(transport=httpx.MockTransport(stub)),
        identity_url=IDENTITY,
        agent_id=AGENT_ID,
        resource="r",
        scope=SCOPE,
        user_agent="ua",
    )
    provider.get_token()

    encoded = stub.requests[0].headers["Authorization"].split(" ", 1)[1]
    assert base64.b64decode(encoded).decode() == f"{AGENT_ID}:{SECRET}"


def test_empty_secret_file_rejected(tmp_path):
    secret_file = tmp_path / "empty.identity-secret"
    secret_file.write_text("\n", encoding="utf-8")
    with pytest.raises(ValueError, match="empty"):
        IdentityTokenProvider.from_secret_file(
            secret_file,
            http=httpx.Client(),
            identity_url=IDENTITY,
            agent_id=AGENT_ID,
            resource="r",
            scope=SCOPE,
            user_agent="ua",
        )


def test_repr_hides_secret_and_token():
    provider = make(IdentityStub(ok("abc.def.ghi")))
    token = provider.get_token()

    assert SECRET not in repr(provider)
    assert "abc.def.ghi" not in repr(token)


def test_logs_never_contain_token_or_secret(caplog):
    caplog.set_level(logging.DEBUG)
    clock = FakeClock()
    stub = IdentityStub(
        ok("abc.def.ghi"),
        httpx.Response(503),
        oauth_error(401, "invalid_client"),
    )
    provider = make(stub, clock, max_attempts=2)
    provider.get_token()
    clock.now += 280
    provider.get_token()  # refresh fails, falls back to cached token

    text = caplog.text
    basic = base64.b64encode(f"{AGENT_ID}:{SECRET}".encode()).decode()
    assert "abc.def.ghi" not in text
    assert SECRET not in text
    assert basic not in text
    assert "refreshed" in text
