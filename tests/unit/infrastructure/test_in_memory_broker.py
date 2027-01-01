import pytest

from flight_baggage_agent.application.ports.broker import (
    BrokerForbiddenError,
    BrokerRejectedError,
    BrokerUnavailableError,
    Envelope,
    MessageConflictError,
    RecipientNotFoundError,
    UnknownMessageError,
)
from flight_baggage_agent.infrastructure.broker import InMemoryBroker, InMemoryBrokerClient

ME = "team_2_baggage"
PEER = "agent_A"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def broker(clock):
    b = InMemoryBroker(clock=clock)
    b.register(ME, PEER)
    return b


@pytest.fixture
def me(broker):
    return InMemoryBrokerClient(broker, ME)


@pytest.fixture
def peer(broker):
    return InMemoryBrokerClient(broker, PEER)


def request_to_me(text: str = "pin dự phòng") -> Envelope:
    return Envelope.new(sender=PEER, recipient=ME, type="request", payload={"text": text})


# -- send ---------------------------------------------------------------------


def test_send_then_receive(peer, me):
    sent = request_to_me()

    result = peer.send(sent)
    (received,) = me.receive()

    assert result.duplicate is False
    assert received.message_id == sent.message_id
    assert received.payload == {"text": "pin dự phòng"}
    assert received.trace_id == sent.trace_id


def test_resend_same_message_is_duplicate_not_copy(peer, me, broker):
    sent = request_to_me()
    peer.send(sent)

    again = peer.send(sent)

    assert again.duplicate is True
    assert len(broker.pending_for(ME)) == 1


def test_reused_id_with_different_content_conflicts(peer):
    sent = request_to_me("a")
    peer.send(sent)
    changed = Envelope(**{**sent.__dict__, "payload": {"text": "b"}})

    with pytest.raises(MessageConflictError):
        peer.send(changed)


def test_unknown_recipient_not_found(peer):
    env = Envelope.new(sender=PEER, recipient="team_99_ghost", type="request", payload={})
    with pytest.raises(RecipientNotFoundError):
        peer.send(env)


def test_from_must_match_identity(broker):
    impostor = InMemoryBrokerClient(broker, PEER, identity="team_7_other")
    with pytest.raises(BrokerForbiddenError):
        impostor.send(request_to_me())


def test_malformed_envelope_rejected(peer):
    bad = Envelope(
        message_id="m-1",
        timestamp="2026-12-09T00:00:00Z",
        sender=PEER,
        recipient=ME,
        type="error",  # type: ignore[arg-type]
        payload={},
    )
    with pytest.raises(BrokerRejectedError):
        peer.send(bad)


def test_pulling_agent_becomes_known(broker):
    newcomer = InMemoryBrokerClient(broker, "team_5_new")
    newcomer.receive()
    sender = InMemoryBrokerClient(broker, PEER)

    sender.send(Envelope.new(sender=PEER, recipient="team_5_new", type="request", payload={}))

    assert len(broker.pending_for("team_5_new")) == 1


# -- receive / redelivery ------------------------------------------------------


def test_unacked_message_redelivered_after_delay(peer, me, clock, broker):
    sent = request_to_me()
    peer.send(sent)
    me.receive()

    clock.now += 4.9
    assert me.receive() == []

    clock.now += 0.1
    (again,) = me.receive()
    assert again.message_id == sent.message_id
    assert broker.attempts(sent.message_id) == 2


def test_receive_respects_limit(peer, me):
    for i in range(3):
        peer.send(request_to_me(str(i)))

    assert len(me.receive(limit=2)) == 2
    assert len(me.receive(limit=2)) == 1


def test_receive_only_own_mailbox(broker, peer):
    peer.send(request_to_me())
    snooper = InMemoryBrokerClient(broker, ME, identity=PEER)

    with pytest.raises(BrokerForbiddenError):
        snooper.receive()


def test_invalid_limit_rejected(me):
    with pytest.raises(BrokerRejectedError):
        me.receive(limit=0)


# -- ack ------------------------------------------------------------------------


def test_ack_success_stops_redelivery(peer, me, clock, broker):
    sent = request_to_me()
    peer.send(sent)
    me.receive()

    me.ack(sent.message_id, "success")
    clock.now += 60

    assert me.receive() == []
    assert broker.is_delivered(sent.message_id)


def test_ack_failed_triggers_redelivery(peer, me, clock):
    sent = request_to_me()
    peer.send(sent)
    me.receive()

    me.ack(sent.message_id, "failed")
    clock.now += 5

    assert [m.message_id for m in me.receive()] == [sent.message_id]


def test_ack_unknown_message(me):
    with pytest.raises(UnknownMessageError):
        me.ack("nope")


def test_ack_by_non_recipient_forbidden(peer, broker):
    sent = request_to_me()
    peer.send(sent)

    with pytest.raises(BrokerForbiddenError):
        peer.ack(sent.message_id)


# -- fault injection -------------------------------------------------------------


def test_injected_fault_raised_once_then_recovers(broker, me):
    broker.inject_failure("receive", BrokerUnavailableError("network down"), times=2)

    with pytest.raises(BrokerUnavailableError):
        me.receive()
    with pytest.raises(BrokerUnavailableError):
        me.receive()
    assert me.receive() == []


def test_reply_round_trip(peer, me):
    peer.send(request_to_me())
    (request,) = me.receive()

    me.send(request.reply(payload={"status": "conditional"}))
    me.ack(request.message_id)
    (response,) = peer.receive()

    assert response.type == "response"
    assert response.reply_to == request.message_id
    assert response.trace_id == request.trace_id
