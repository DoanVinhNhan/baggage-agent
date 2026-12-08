import logging
import threading

import pytest

from flight_baggage_agent.application.ports.broker import (
    BrokerForbiddenError,
    BrokerUnavailableError,
    Envelope,
    RecipientNotFoundError,
)
from flight_baggage_agent.infrastructure.broker import InMemoryBroker, InMemoryBrokerClient
from flight_baggage_agent.infrastructure.persistence import InMemoryMessageStore
from flight_baggage_agent.interfaces.broker import BrokerWorker, Outcome, WorkerFatalError

ME = "team_2_baggage"
PEER = "agent_A"
SECRET_PAYLOAD = "passport 123456789"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class ReplyHandler:
    """Answers each request; can be scripted to fail the first N calls."""

    def __init__(self, broker: InMemoryBroker | None = None, fail_times: int = 0):
        self.calls: list[str] = []
        self.fail_times = fail_times
        self.broker = broker
        self.delivered_during_handle: list[bool] = []

    def handle(self, envelope: Envelope) -> list[Envelope]:
        self.calls.append(envelope.message_id)
        if self.broker is not None:
            self.delivered_during_handle.append(self.broker.is_delivered(envelope.message_id))
        if len(self.calls) <= self.fail_times:
            raise RuntimeError(f"boom {SECRET_PAYLOAD}")
        if envelope.type != "request":
            return []
        return [envelope.reply(payload={"status": "allowed"})]


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def broker(clock):
    b = InMemoryBroker(clock=clock)
    b.register(ME, PEER)
    return b


@pytest.fixture
def peer(broker):
    return InMemoryBrokerClient(broker, PEER)


def make_worker(broker, handler, clock, **kwargs) -> BrokerWorker:
    return BrokerWorker(
        client=InMemoryBrokerClient(broker, ME),
        handler=handler,
        store=InMemoryMessageStore(clock=clock),
        clock=clock,
        **kwargs,
    )


def send_request(peer, text: str = SECRET_PAYLOAD) -> Envelope:
    env = Envelope.new(sender=PEER, recipient=ME, type="request", payload={"text": text})
    peer.send(env)
    return env


# -- happy path ---------------------------------------------------------------


def test_request_is_answered_then_acked(broker, peer, clock):
    handler = ReplyHandler(broker)
    worker = make_worker(broker, handler, clock)
    request = send_request(peer)

    assert worker.poll_once() == 1

    (response,) = peer.receive()
    assert response.reply_to == request.message_id
    assert response.trace_id == request.trace_id
    assert broker.is_delivered(request.message_id)
    # ACK happened only after the handler ran
    assert handler.delivered_during_handle == [False]


# -- duplicates -----------------------------------------------------------------


def test_redelivery_after_lost_ack_is_not_reprocessed(broker, peer, clock):
    handler = ReplyHandler()
    worker = make_worker(broker, handler, clock)
    request = send_request(peer)
    broker.inject_failure("ack", BrokerUnavailableError("ack lost"))

    worker.poll_once()  # handled, reply sent, ACK lost
    clock.now += 5
    worker.poll_once()  # redelivered -> ACK only

    assert handler.calls == [request.message_id]
    assert len(peer.receive()) == 1
    assert broker.is_delivered(request.message_id)


def test_duplicate_in_same_batch_handled_once(broker, peer, clock):
    handler = ReplyHandler()
    worker = make_worker(broker, handler, clock)
    request = send_request(peer)
    (delivered,) = InMemoryBrokerClient(broker, ME).receive()
    clock.now += 5

    worker.process(delivered)
    outcome = worker.process(delivered)

    assert outcome is Outcome.DUPLICATE_DONE
    assert handler.calls == [request.message_id]


# -- reply send failure ---------------------------------------------------------


def test_failed_reply_send_resends_same_reply_without_rehandling(broker, peer, clock):
    handler = ReplyHandler()
    worker = make_worker(broker, handler, clock)
    request = send_request(peer)
    broker.inject_failure("send", BrokerUnavailableError("network down"))

    worker.poll_once()
    assert not broker.is_delivered(request.message_id)  # ACK failed -> redelivery

    clock.now += 5
    worker.poll_once()

    assert handler.calls == [request.message_id]
    responses = peer.receive()
    assert len(responses) == 1
    assert broker.is_delivered(request.message_id)


def test_reply_to_vanished_recipient_does_not_loop(broker, clock):
    handler = ReplyHandler()
    worker = make_worker(broker, handler, clock)
    broker.register("team_9_gone")
    InMemoryBrokerClient(broker, "team_9_gone").send(
        Envelope.new(sender="team_9_gone", recipient=ME, type="request", payload={})
    )
    broker.inject_failure("send", RecipientNotFoundError("gone"))

    worker.poll_once()
    clock.now += 60

    assert worker.poll_once() == 0
    assert len(handler.calls) == 1


# -- handler failures ---------------------------------------------------------


def test_handler_failure_acks_failed_then_succeeds_on_redelivery(broker, peer, clock):
    handler = ReplyHandler(fail_times=1)
    worker = make_worker(broker, handler, clock)
    request = send_request(peer)

    worker.poll_once()
    assert not broker.is_delivered(request.message_id)

    clock.now += 5
    worker.poll_once()

    assert len(handler.calls) == 2
    assert len(peer.receive()) == 1
    assert broker.is_delivered(request.message_id)


def test_poison_message_given_up_with_error_reply(broker, peer, clock):
    handler = ReplyHandler(fail_times=99)

    def error_reply(envelope, err):
        return [envelope.reply(payload={"error": {"code": "internal_error"}})]

    worker = make_worker(broker, handler, clock, max_handler_attempts=3, error_reply=error_reply)
    request = send_request(peer)

    outcomes = []
    for _ in range(3):
        outcomes.append(worker.process(InMemoryBrokerClient(broker, ME).receive()[0]))
        clock.now += 5

    assert outcomes[-1] is Outcome.GAVE_UP
    assert len(handler.calls) == 3
    (error,) = peer.receive()
    assert error.payload == {"error": {"code": "internal_error"}}
    assert error.reply_to == request.message_id
    assert broker.is_delivered(request.message_id)


def test_poison_message_without_error_reply_is_acked(broker, peer, clock):
    handler = ReplyHandler(fail_times=99)
    worker = make_worker(broker, handler, clock, max_handler_attempts=2)
    request = send_request(peer)

    worker.poll_once()
    clock.now += 5
    worker.poll_once()

    assert broker.is_delivered(request.message_id)
    assert peer.receive() == []


def test_reply_with_wrong_sender_counts_as_failure(broker, peer, clock):
    class Impersonator:
        def handle(self, envelope):
            return [Envelope.new(sender="team_7_other", recipient=PEER, type="response", payload={})]

    worker = make_worker(broker, Impersonator(), clock, max_handler_attempts=1)
    send_request(peer)

    worker.poll_once()

    assert peer.receive() == []


# -- receive failures / reconnect ---------------------------------------------


def test_receive_failures_make_worker_unready_until_success(broker, clock):
    worker = make_worker(broker, ReplyHandler(), clock, unhealthy_after=2)
    broker.inject_failure("receive", BrokerUnavailableError("down"), times=2)

    for _ in range(2):
        with pytest.raises(BrokerUnavailableError):
            worker.poll_once()
    assert worker.is_ready() is False

    worker.poll_once()
    assert worker.is_ready() is True


def test_forbidden_on_receive_is_fatal(broker, clock):
    worker = make_worker(broker, ReplyHandler(), clock)
    broker.inject_failure("receive", BrokerForbiddenError("agent_id mismatch"))

    with pytest.raises(WorkerFatalError):
        worker.poll_once()


class RecordingStop(threading.Event):
    """Stop event that records backoff waits instead of sleeping."""

    def __init__(self):
        super().__init__()
        self.waits: list[float] = []

    def wait(self, timeout=None):
        self.waits.append(timeout)
        return False


def test_run_forever_reconnects_with_exponential_backoff(broker, peer, clock):
    handler = ReplyHandler()
    worker = make_worker(broker, handler, clock, initial_backoff=1, max_backoff=3)
    broker.inject_failure("receive", BrokerUnavailableError("down"), times=4)
    request = send_request(peer)
    stop = RecordingStop()

    original = worker.poll_once

    def poll_then_stop():
        count = original()
        if count:
            stop.set()
        return count

    worker.poll_once = poll_then_stop  # type: ignore[method-assign]
    worker.run_forever(stop)

    assert stop.waits == [1, 2, 3, 3]
    assert handler.calls == [request.message_id]


# -- logging ----------------------------------------------------------------------


def test_logs_have_ids_but_no_payload(broker, peer, clock, caplog):
    caplog.set_level(logging.DEBUG)
    worker = make_worker(broker, ReplyHandler(fail_times=1), clock)
    request = send_request(peer)

    worker.poll_once()
    clock.now += 5
    worker.poll_once()

    assert request.message_id in caplog.text
    assert request.trace_id in caplog.text
    assert SECRET_PAYLOAD not in caplog.text
