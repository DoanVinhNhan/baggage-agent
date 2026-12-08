import pytest

from flight_baggage_agent.application.ports.broker import Envelope, InvalidEnvelopeError

WIRE = {
    "message_id": "m-123",
    "timestamp": "2026-11-23T08:00:00Z",
    "from": "agent_A",
    "to": "team_2_baggage",
    "type": "request",
    "payload": {"query": "pin dự phòng 20000mAh"},
    "conversation_id": "conv-1",
    "trace_id": "trace-42",
}


def test_from_wire_maps_broker_fields():
    env = Envelope.from_wire(WIRE)

    assert env.message_id == "m-123"
    assert env.sender == "agent_A"
    assert env.recipient == "team_2_baggage"
    assert env.type == "request"
    assert env.payload == {"query": "pin dự phòng 20000mAh"}
    assert env.conversation_id == "conv-1"
    assert env.reply_to is None
    assert env.trace_id == "trace-42"


def test_to_wire_omits_trace_id_and_empty_optionals():
    wire = Envelope.from_wire(WIRE).to_wire()

    assert wire == {k: v for k, v in WIRE.items() if k != "trace_id"}
    assert "reply_to" not in wire


def test_new_fills_id_timestamp_and_trace():
    env = Envelope.new(sender="team_2_baggage", recipient="agent_A", type="request", payload={})

    assert env.message_id and env.trace_id
    assert env.timestamp.endswith("Z")
    assert Envelope.from_wire(env.to_wire()).message_id == env.message_id


def test_reply_links_to_original():
    request = Envelope.from_wire(WIRE)

    reply = request.reply(payload={"status": "allowed"})

    assert reply.sender == "team_2_baggage"
    assert reply.recipient == "agent_A"
    assert reply.type == "response"
    assert reply.reply_to == "m-123"
    assert reply.conversation_id == "conv-1"
    assert reply.trace_id == "trace-42"
    assert reply.message_id != request.message_id


@pytest.mark.parametrize(
    "patch",
    [
        {"message_id": ""},
        {"message_id": " m-1"},
        {"from": None},
        {"to": ""},
        {"type": "error"},  # Broker only accepts request/response/final
        {"payload": "text"},
        {"payload": None},
        {"timestamp": "yesterday"},
        {"reply_to": 42},
    ],
)
def test_invalid_envelopes_rejected(patch):
    data = {**WIRE, **patch}
    with pytest.raises(InvalidEnvelopeError):
        Envelope.from_wire(data)


def test_non_object_rejected():
    with pytest.raises(InvalidEnvelopeError):
        Envelope.from_wire(["not", "an", "object"])  # type: ignore[arg-type]
