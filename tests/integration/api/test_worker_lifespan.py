"""The Broker worker starts, reports readiness and stops with the API (ADR-001)."""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from flight_baggage_agent.application.ports.baggage import AGENT_ID
from flight_baggage_agent.application.ports.broker import BrokerForbiddenError, Envelope
from flight_baggage_agent.application.queries.health import HealthService
from flight_baggage_agent.infrastructure.broker import InMemoryBroker, InMemoryBrokerClient
from flight_baggage_agent.infrastructure.persistence import InMemoryMessageStore
from flight_baggage_agent.interfaces.api.app import create_app
from flight_baggage_agent.interfaces.broker import BrokerWorker, WorkerThread

PEER = "team_4_travel"


class Echo:
    def handle(self, envelope):
        return [envelope.reply(payload={"status": "ok"})]


class PacedClient(InMemoryBrokerClient):
    """The fake returns at once; a short pause stands in for long polling."""

    def receive(self, *, wait_seconds=20, limit=10):
        time.sleep(0.005)
        return super().receive(wait_seconds=wait_seconds, limit=limit)


@pytest.fixture
def broker():
    broker = InMemoryBroker()
    broker.register(AGENT_ID, PEER)
    return broker


def build(broker):
    worker = BrokerWorker(client=PacedClient(broker, AGENT_ID), handler=Echo(),
                          store=InMemoryMessageStore())
    thread = WorkerThread(worker)
    app = create_app(agent_id=AGENT_ID, version="1.1", health=HealthService(), worker=thread)
    return thread, app


def eventually(check, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.01)
    return False


def test_worker_answers_while_the_api_runs_and_stops_with_it(broker):
    thread, app = build(broker)
    assert not thread.is_ready()
    with TestClient(app) as api:
        response = api.get("/health")
        assert response.status_code == 200
        assert response.json()["checks"] == {"broker_worker": "ok"}
        InMemoryBrokerClient(broker, PEER).send(
            Envelope.new(sender=PEER, recipient=AGENT_ID, type="request", payload={}))
        assert eventually(lambda: broker.sent_by(AGENT_ID))
    assert not thread.is_ready()
    assert "broker-worker" not in {t.name for t in threading.enumerate()}


def test_worker_stopped_by_a_configuration_error_makes_health_fail(broker):
    broker.inject_failure("receive", BrokerForbiddenError("wrong agent_id"))
    _, app = build(broker)
    with TestClient(app) as api:
        assert eventually(lambda: api.get("/health").status_code == 503)
        assert api.get("/health").json()["checks"] == {"broker_worker": "fail"}


def test_stop_does_not_wait_forever_for_a_busy_handler():
    release, busy = threading.Event(), threading.Event()

    class Stuck:
        def run_forever(self, stop):
            busy.set()
            release.wait(5)

        def is_ready(self):
            return True

    thread = WorkerThread(Stuck(), stop_timeout=0.05)
    thread.start()
    assert busy.wait(2)
    started = time.monotonic()
    thread.stop()
    assert time.monotonic() - started < 2
    release.set()
