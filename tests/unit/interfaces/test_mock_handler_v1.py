import json
from pathlib import Path

import pytest

from flight_baggage_agent.application.ports.baggage import AGENT_ID
from flight_baggage_agent.application.ports.broker import Envelope
from flight_baggage_agent.infrastructure.broker import InMemoryBroker, InMemoryBrokerClient
from flight_baggage_agent.infrastructure.persistence import InMemoryMessageStore
from flight_baggage_agent.interfaces.broker import BrokerWorker
from flight_baggage_agent.interfaces.broker.mock_handler import MockBaggageHandlerV1
from flight_baggage_agent.interfaces.contracts.v1 import RESPONSE

EXAMPLES = Path(__file__).resolve().parents[3] / "contracts/v1/examples"


@pytest.mark.parametrize("name", ["agent", "check", "allowance", "packing", "followup"])
def test_supported_services_on_existing_worker(name):
    data = json.loads((EXAMPLES / f"request-{name}.json").read_text(encoding="utf-8"))
    request = Envelope.from_wire(dict(data, trace_id="test-trace"))
    broker = InMemoryBroker()
    broker.register(AGENT_ID, request.sender)
    caller = InMemoryBrokerClient(broker, request.sender)
    worker = BrokerWorker(client=InMemoryBrokerClient(broker, AGENT_ID),
                          handler=MockBaggageHandlerV1(), store=InMemoryMessageStore())
    caller.send(request)
    worker.poll_once()
    reply, = caller.receive()
    assert reply.reply_to == request.message_id and reply.trace_id == request.trace_id
    assert reply.conversation_id == request.conversation_id
    result = RESPONSE.validate_python(reply.payload)
    assert result.mock and result.status == "insufficient_information"
    assert result.capability == request.payload["capability"]
    assert not result.sources and not result.contributors
    assert broker.is_delivered(request.message_id)
    worker.process(request)
    assert len(broker.sent_by(AGENT_ID)) == 1


def test_mock_does_not_respond_to_responses_or_accept_old_version():
    old = Envelope.new(sender="caller", recipient=AGENT_ID, type="request",
                       payload={"contract_version": "0.1.0"})
    handler = MockBaggageHandlerV1()
    response, = handler.handle(old)
    assert response.payload["error"]["code"] == "unsupported_contract_version"
    assert handler.handle(response) == []
