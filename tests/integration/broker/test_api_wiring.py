"""apps/api/main.py wiring: API + worker + HTTP adapter against a fake Broker server."""

import importlib.util
import json
import time
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from flight_baggage_agent.application.orchestrators.baggage_agent import Answer
from flight_baggage_agent.application.orchestrators.baggage_assistant import BaggageAssistant
from flight_baggage_agent.application.ports.agent import Call
from flight_baggage_agent.application.ports.baggage import AGENT_ID
from flight_baggage_agent.application.ports.broker import Envelope
from flight_baggage_agent.application.queries.health import HealthService
from flight_baggage_agent.infrastructure.broker import (
    InMemoryBroker,
    InMemoryBrokerClient,
    PartnerFormat,
)
from flight_baggage_agent.infrastructure.settings import Settings
from flight_baggage_agent.interfaces.api.app import create_app

PEER = "team_4_travel"
MAIN = Path(__file__).resolve().parents[3] / "apps/api/main.py"


@pytest.fixture(scope="module")
def main():
    spec = importlib.util.spec_from_file_location("api_main", MAIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def settings(**fields):
    return Settings(_env_file=None, **{"agent_id": AGENT_ID, "agent_secret_file": None, **fields})


def http_for(broker):
    """Expose an InMemoryBroker through the real Broker's three routes."""

    def serve(request):
        if request.url.path == "/send":
            body = json.loads(request.content)
            trace = request.headers["X-Trace-Id"]
            result = broker.send(body["from"], Envelope.from_wire({**body, "trace_id": trace}))
            return httpx.Response(202, json={"duplicate": result.duplicate})
        if request.url.path == "/receive":
            time.sleep(0.005)
            agent = request.url.params["agent_id"]
            batch = broker.receive(agent, agent, int(request.url.params["limit"]))
            return httpx.Response(
                200, json=[{**e.to_wire(), "trace_id": e.trace_id} for e in batch])
        body = json.loads(request.content)
        broker.ack(body["agent_id"], body["agent_id"], request.url.path.split("/")[2],
                   body["status"])
        return httpx.Response(200, json={})

    return httpx.Client(transport=httpx.MockTransport(serve))


def test_request_is_answered_through_http_while_the_api_runs(main):
    broker = InMemoryBroker()
    broker.register(AGENT_ID, PEER)
    core = Mock(strict=True)
    core.ask.return_value = Answer("Còn 0,8 kg.", {}, 1, [], [], "calculation")
    client = main.build_broker_client(
        settings(broker_url="http://broker.test:8080"), http_for(broker), None)
    worker = main.build_worker(client, BaggageAssistant(core, Mock()))
    app = create_app(agent_id=AGENT_ID, version="1.1", health=HealthService(), worker=worker)
    request = Envelope.new(
        sender=PEER, recipient=AGENT_ID, type="request", conversation_id="c1", trace_id="t1",
        payload={"contract_version": "1.0.0", "capability": "baggage_allowance", "question": "?"})

    with TestClient(app) as api:
        InMemoryBrokerClient(broker, PEER).send(request)
        deadline = time.monotonic() + 5
        while not broker.is_delivered(request.message_id) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert api.get("/health").json()["checks"] == {"broker_worker": "ok"}

    reply, = broker.sent_by(AGENT_ID)
    assert reply.payload["answer"] == "Còn 0,8 kg." and reply.trace_id == "t1"
    assert broker.is_delivered(request.message_id)


def test_https_broker_requires_identity(main):
    with pytest.raises(ValueError, match="AGENT_SECRET_FILE"):
        main.build_broker_client(settings(broker_url="https://broker.test"), httpx.Client(), None)


def test_plain_http_broker_never_gets_the_token(main):
    seen = []
    http = httpx.Client(transport=httpx.MockTransport(
        lambda request: seen.append(request) or httpx.Response(200, json=[])))
    client = main.build_broker_client(settings(broker_url="http://broker.test"), http, Mock())
    client.receive()
    assert "Authorization" not in seen[0].headers


def test_worker_refuses_an_agent_id_the_contract_does_not_answer_for(main):
    client = InMemoryBrokerClient(InMemoryBroker(), "team_2_other")
    with pytest.raises(ValueError, match="AGENT_ID"):
        main.build_worker(client, Mock())


WEATHER = "team_13_weather_agent"
WEATHER_FORMAT = PartnerFormat(
    capabilities=frozenset({"forecast"}),
    encode=lambda capability, question: {"capability": capability, "q": question},
    decode=lambda payload: payload["text"],
)


def registry_http(*online):
    cards = [{"agent_id": a, "status": "ONLINE", "capabilities": ["forecast"]} for a in online]
    return httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=cards)))


def test_partners_are_off_until_a_format_is_confirmed(main):
    assert main.build_partners(settings(), registry_http(), Mock(), formats={}) is None


def test_assistant_asks_a_partner_through_the_broker_while_handling_a_request(main):
    broker = InMemoryBroker()
    broker.register(AGENT_ID, PEER, WEATHER)
    client = main.build_broker_client(
        settings(broker_url="http://broker.test:8080"), http_for(broker), None)
    partners = main.build_partners(
        settings(), registry_http(WEATHER), client, formats={WEATHER: WEATHER_FORMAT})
    planner = Mock()
    planner.start.return_value.step.side_effect = [
        [Call("weather", {"question": "Hà Nội ngày 2027-01-02 có mưa không?"})],
        "Trời có mưa, bạn nên đem áo khoác chống nước.",
    ]
    worker = main.build_worker(
        client, BaggageAssistant(Mock(strict=True), planner, partners), partners)
    app = create_app(agent_id=AGENT_ID, version="1.1", health=HealthService(), worker=worker)
    request = Envelope.new(
        sender=PEER, recipient=AGENT_ID, type="request", conversation_id="c1", trace_id="t1",
        payload={"contract_version": "1.0.0", "capability": "baggage_packing_advice",
                 "question": "Tôi nên soạn đồ gì đi Hà Nội?"})
    weather = InMemoryBrokerClient(broker, WEATHER)

    with TestClient(app):
        InMemoryBrokerClient(broker, PEER).send(request)
        deadline = time.monotonic() + 5
        while not broker.is_delivered(request.message_id) and time.monotonic() < deadline:
            for question in weather.receive():
                weather.send(question.reply(payload={"text": "Có mưa, 15 độ."}))
                weather.ack(question.message_id)
            time.sleep(0.01)

    question, answer = broker.sent_by(AGENT_ID)
    assert question.recipient == WEATHER and question.trace_id == "t1"
    assert question.conversation_id != "c1"  # each partner has its own conversation
    assert question.payload == {
        "capability": "forecast", "q": "Hà Nội ngày 2027-01-02 có mưa không?"}
    assert answer.recipient == PEER and answer.payload["status"] == "ok"
    assert answer.payload["contributors"] == [{"agent_id": WEATHER, "capability": "forecast"}]
    assert not answer.payload["mock"]
    assert broker.pending_for(AGENT_ID) == []
