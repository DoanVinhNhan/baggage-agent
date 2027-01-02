"""HTTP adapter against the Broker team's swagger.yaml 1.2.0 (no network)."""

import json
import logging

import httpx
import pytest

from flight_baggage_agent.application.ports.broker import (
    BrokerForbiddenError,
    BrokerRejectedError,
    BrokerUnauthorizedError,
    BrokerUnavailableError,
    Envelope,
    MessageConflictError,
    RecipientNotFoundError,
    UnknownMessageError,
)
from flight_baggage_agent.application.ports.token_provider import (
    AccessToken,
    InvalidClientError,
    TransientTokenError,
)
from flight_baggage_agent.infrastructure.broker import HttpBrokerClient

ME = "team_2_baggage"
HTTP_URL = "http://broker.test:8080"
HTTPS_URL = "https://broker.test"


class Server:
    """Answers scripted responses and records the requests."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request):
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class Tokens:
    def __init__(self, error=None):
        self.generation, self.error = 1, error

    def get_token(self):
        if self.error:
            raise self.error
        return AccessToken(value=f"jwt-{self.generation}", expires_at=1e9)

    def invalidate(self):
        self.generation += 1


def client(server, *, url=HTTP_URL, tokens=None):
    http = httpx.Client(transport=httpx.MockTransport(server))
    return HttpBrokerClient(http=http, base_url=url, agent_id=ME, user_agent="test-agent/1",
                            token_provider=tokens)


def message(**changes):
    fields = dict(sender=ME, recipient="team_4_travel", type="response", payload={"a": "é"},
                  conversation_id="c1", reply_to="m0", trace_id="trace-42")
    return Envelope.new(**{**fields, **changes})


def call(name, broker):
    return {
        "send": lambda: broker.send(message()),
        "receive": lambda: broker.receive(),
        "ack": lambda: broker.ack("m1"),
    }[name]()


# -- requests -----------------------------------------------------------------


def test_send_posts_the_envelope_with_its_trace_id():
    server = Server(httpx.Response(202, json={"duplicate": False, "trace_id": "trace-42"}))
    envelope = message()

    result = client(server).send(envelope)

    request, = server.requests
    assert (request.method, str(request.url)) == ("POST", f"{HTTP_URL}/send")
    assert json.loads(request.content) == envelope.to_wire()
    assert request.headers["X-Trace-Id"] == "trace-42"
    assert request.headers["User-Agent"] == "test-agent/1"
    assert (result.message_id, result.duplicate, result.trace_id) == (
        envelope.message_id, False, "trace-42")


def test_send_reports_a_duplicate():
    server = Server(httpx.Response(202, json={"duplicate": True}))
    assert client(server).send(message()).duplicate is True


@pytest.mark.parametrize("trace_id", [None, "", "bad\r\nX-Evil: 1", "đội 2"])
def test_trace_id_unusable_as_a_header_falls_back_to_the_message_id(trace_id):
    server = Server(httpx.Response(202, json={}))
    envelope = message()
    object.__setattr__(envelope, "trace_id", trace_id)
    client(server).send(envelope)
    assert server.requests[0].headers["X-Trace-Id"] == envelope.message_id


def test_receive_long_polls_for_this_agent_and_keeps_the_trace():
    wire = {**message(sender="team_4_travel", recipient=ME).to_wire(), "trace_id": "trace-7"}
    server = Server(httpx.Response(200, json=[wire]))

    received, = client(server).receive(wait_seconds=20, limit=5)

    request, = server.requests
    assert request.method == "GET" and request.url.path == "/receive"
    assert dict(request.url.params) == {"agent_id": ME, "wait": "20", "limit": "5"}
    # The read timeout must outlast the long poll.
    assert request.extensions["timeout"]["read"] > 20
    assert received.trace_id == "trace-7" and received.payload == {"a": "é"}


def test_one_malformed_message_does_not_hide_the_others(caplog):
    good = message(sender="team_4_travel", recipient=ME).to_wire()
    bad = {"message_id": "bad-1", "payload": {"passport": "B1234567"}}
    server = Server(httpx.Response(200, json=[bad, good]))
    with caplog.at_level(logging.WARNING):
        received, = client(server).receive()
    assert received.message_id == good["message_id"]
    assert "bad-1" in caplog.text and "B1234567" not in caplog.text


@pytest.mark.parametrize("response", [
    httpx.Response(200, text="<html>"), httpx.Response(200, json={"not": "a list"}),
])
def test_unreadable_receive_body_is_a_temporary_failure(response):
    with pytest.raises(BrokerUnavailableError):
        client(Server(response)).receive()


def test_ack_names_this_agent_and_escapes_the_message_id():
    server = Server(httpx.Response(200, json={"status": "Delivered"}))
    client(server).ack("a/b c", "failed")
    request, = server.requests
    assert request.method == "POST"
    assert request.url.raw_path == b"/messages/a%2Fb%20c/ack"
    assert json.loads(request.content) == {"agent_id": ME, "status": "failed"}


# -- errors -------------------------------------------------------------------


@pytest.mark.parametrize("operation,status,error", [
    ("send", 400, BrokerRejectedError),
    ("send", 401, BrokerUnauthorizedError),
    ("send", 403, BrokerForbiddenError),
    ("send", 404, RecipientNotFoundError),
    ("send", 409, MessageConflictError),
    ("send", 413, BrokerRejectedError),
    ("send", 429, BrokerUnavailableError),
    ("send", 500, BrokerUnavailableError),
    ("receive", 400, BrokerRejectedError),
    ("receive", 401, BrokerUnauthorizedError),
    ("receive", 403, BrokerForbiddenError),
    # A proxy can answer 404 while the Broker restarts: keep trying.
    ("receive", 404, BrokerUnavailableError),
    ("receive", 503, BrokerUnavailableError),
    ("ack", 403, BrokerForbiddenError),
    ("ack", 404, UnknownMessageError),
    ("ack", 500, BrokerUnavailableError),
])
def test_status_codes_map_to_port_errors(operation, status, error):
    body = {"code": status, "message": "reason from broker"}
    with pytest.raises(error, match="reason from broker"):
        call(operation, client(Server(httpx.Response(status, json=body))))


@pytest.mark.parametrize("operation", ["send", "receive", "ack"])
@pytest.mark.parametrize("failure", [httpx.ConnectError("down"), httpx.ReadTimeout("slow")])
def test_network_failures_are_temporary(operation, failure):
    with pytest.raises(BrokerUnavailableError):
        call(operation, client(Server(failure)))


def test_redirect_is_not_followed():
    server = Server(httpx.Response(307, headers={"Location": "https://elsewhere.test/send"}))
    with pytest.raises(BrokerRejectedError):
        client(server).send(message())
    assert len(server.requests) == 1


# -- authentication -------------------------------------------------------------


def test_no_authorization_header_without_a_token_provider():
    server = Server(httpx.Response(200, json=[]))
    client(server).receive()
    assert "Authorization" not in server.requests[0].headers


def test_token_is_never_allowed_over_plain_http():
    with pytest.raises(ValueError, match="https"):
        client(Server(), url=HTTP_URL, tokens=Tokens())


def test_token_is_sent_over_https_and_refreshed_once_on_401():
    server = Server(httpx.Response(401, json={}), httpx.Response(200, json=[]))
    client(server, url=HTTPS_URL, tokens=Tokens()).receive()
    assert [r.headers["Authorization"] for r in server.requests] == ["Bearer jwt-1", "Bearer jwt-2"]


def test_second_401_stops_and_does_not_leak_the_token():
    server = Server(httpx.Response(401, json={}), httpx.Response(401, json={}))
    with pytest.raises(BrokerUnauthorizedError) as caught:
        client(server, url=HTTPS_URL, tokens=Tokens()).receive()
    assert len(server.requests) == 2 and "jwt-" not in str(caught.value)


@pytest.mark.parametrize("token_error,error", [
    (TransientTokenError("identity down"), BrokerUnavailableError),
    (InvalidClientError("bad secret"), BrokerUnauthorizedError),
])
def test_token_failures_become_broker_errors(token_error, error):
    with pytest.raises(error):
        client(Server(), url=HTTPS_URL, tokens=Tokens(token_error)).receive()
