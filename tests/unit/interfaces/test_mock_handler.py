import json
from pathlib import Path

from flight_baggage_agent.application.ports.broker import Envelope
from flight_baggage_agent.infrastructure.broker import InMemoryBroker, InMemoryBrokerClient
from flight_baggage_agent.infrastructure.persistence import InMemoryMessageStore
from flight_baggage_agent.interfaces.broker import BrokerWorker
from flight_baggage_agent.interfaces.broker.mock_handler import (
    MockBaggageHandler,
    internal_error_reply,
)
from flight_baggage_agent.interfaces.contracts.v0 import ResponsePayload

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "contracts" / "v0" / "examples" / "request-check-cabin-item.json"


def example_request(**payload_patch) -> Envelope:
    data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    data["payload"].update(payload_patch)
    return Envelope.from_wire(data)


def only_response(outputs: list[Envelope]) -> tuple[Envelope, ResponsePayload]:
    (reply,) = outputs
    return reply, ResponsePayload.model_validate(reply.payload)


def test_valid_request_gets_mock_manual_review():
    request = example_request()

    reply, payload = only_response(MockBaggageHandler().handle(request))

    assert reply.type == "response"
    assert reply.reply_to == request.message_id
    assert reply.conversation_id == request.conversation_id
    assert reply.trace_id == request.trace_id
    assert payload.status == "ok"
    assert payload.operation == "check_cabin_item"
    assert payload.result.mock is True
    assert payload.result.decision.status == "manual_review_required"
    assert payload.result.baggage_type == "cabin"
    assert [i.item_id for i in payload.result.items] == ["item-1"]


def test_missing_item_ids_get_generated():
    request = example_request(
        input={"raw_text": "dao và kéo", "items": [{"raw_name": "dao"}, {"raw_name": "kéo"}]}
    )

    _, payload = only_response(MockBaggageHandler().handle(request))

    assert [i.item_id for i in payload.result.items] == ["item-1", "item-2"]


def test_invalid_payload_returns_error_without_echoing_input():
    request = example_request(input={"raw_text": "", "items": [{"raw_name": "SECRET-ITEM-NAME"}]})

    reply, payload = only_response(MockBaggageHandler().handle(request))

    assert reply.type == "response"  # Broker has no "error" type
    assert payload.status == "error"
    assert payload.error.code == "invalid_payload"
    assert payload.error.details
    assert "SECRET-ITEM-NAME" not in json.dumps(reply.payload, ensure_ascii=False)


def test_unsupported_version():
    _, payload = only_response(MockBaggageHandler().handle(example_request(contract_version="1.0.0")))
    assert payload.error.code == "unsupported_contract_version"


def test_unsupported_operation():
    _, payload = only_response(MockBaggageHandler().handle(example_request(operation="fly_drone")))
    assert payload.error.code == "unsupported_operation"


def test_responses_addressed_to_agent_are_not_answered():
    response = Envelope.new(
        sender="agent_A", recipient="team_2_baggage", type="response", payload={"x": 1}
    )
    assert MockBaggageHandler().handle(response) == []


def test_internal_error_reply_follows_contract():
    request = example_request()

    reply, payload = only_response(internal_error_reply(request, RuntimeError("x")))

    assert reply.reply_to == request.message_id
    assert payload.error.code == "internal_error"
    assert payload.error.retryable is True


def test_end_to_end_through_worker_and_fake_broker():
    broker = InMemoryBroker()
    broker.register("team_2_baggage", "team_0_example_client")
    client = InMemoryBrokerClient(broker, "team_0_example_client")
    worker = BrokerWorker(
        client=InMemoryBrokerClient(broker, "team_2_baggage"),
        handler=MockBaggageHandler(),
        store=InMemoryMessageStore(),
        error_reply=internal_error_reply,
    )
    request = example_request()
    client.send(request)

    worker.poll_once()

    (reply,) = client.receive()
    assert reply.reply_to == request.message_id
    assert ResponsePayload.model_validate(reply.payload).result.mock is True
    assert broker.is_delivered(request.message_id)
