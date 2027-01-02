"""Broker worker + the real answer_request path, on the in-memory Broker.

Only the model-facing core is scripted; envelope, session, contract, dedup and
ACK code is the production code.
"""

from unittest.mock import Mock

import pytest

from flight_baggage_agent.application.orchestrators.baggage_agent import Answer
from flight_baggage_agent.application.orchestrators.baggage_assistant import BaggageAssistant
from flight_baggage_agent.application.ports.baggage import AGENT_ID
from flight_baggage_agent.application.ports.broker import Envelope
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.infrastructure.broker import InMemoryBroker, InMemoryBrokerClient
from flight_baggage_agent.infrastructure.persistence import (
    InMemoryMessageStore,
    InMemorySessionStore,
)
from flight_baggage_agent.interfaces.broker import BrokerWorker
from flight_baggage_agent.interfaces.broker.assistant_handler import (
    AssistantHandler,
    service_unavailable_reply,
)
from flight_baggage_agent.interfaces.contracts.v1 import RESPONSE

PEER = "team_4_travel"
OTHER = "team_13_weather"


class Core:
    """Scripted specialist. Records the history each question arrived with."""

    strict = True

    def __init__(self, *failures):
        self.failures = list(failures)
        self.histories = []

    def ask(self, question, session, *, images=(), capability=None):
        self.histories.append([user for user, _ in session.history])
        if self.failures:
            raise self.failures.pop(0)
        session.history.append((question, "ok"))
        return Answer("Còn 0,8 kg theo số liệu bạn nêu.", {}, 1, [], [], "calculation")


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class Harness:
    def __init__(self, core):
        self.core, self.clock = core, Clock()
        self.broker = InMemoryBroker(clock=self.clock)
        self.broker.register(AGENT_ID, PEER, OTHER)
        self.worker = BrokerWorker(
            client=InMemoryBrokerClient(self.broker, AGENT_ID),
            handler=AssistantHandler(BaggageAssistant(core, Mock()), InMemorySessionStore()),
            store=InMemoryMessageStore(clock=self.clock),
            error_reply=service_unavailable_reply,
        )

    def send(self, question="7 kg trừ 6,2 kg?", *, sender=PEER, conversation="trip-1",
             type="request", **fields):
        payload = {"contract_version": "1.0.0", "capability": "baggage_allowance",
                   "question": question, **fields}
        envelope = Envelope.new(sender=sender, recipient=AGENT_ID, type=type, payload=payload,
                                conversation_id=conversation, trace_id="trace-1")
        InMemoryBrokerClient(self.broker, sender).send(envelope)
        return envelope

    def replies(self):
        return self.broker.sent_by(AGENT_ID)


def test_request_gets_a_contract_v1_answer_and_is_acked():
    h = Harness(Core())
    request = h.send()

    h.worker.poll_once()

    reply, = h.replies()
    assert (reply.recipient, reply.type) == (PEER, "response")
    assert reply.reply_to == request.message_id
    assert reply.conversation_id == "trip-1" and reply.trace_id == "trace-1"
    body = RESPONSE.validate_python(reply.payload)
    assert body.status == "ok" and body.mock is False and "0,8 kg" in body.answer
    assert h.broker.is_delivered(request.message_id)


def test_same_sender_and_conversation_continue_one_session():
    h = Harness(Core())
    h.send("câu một")
    h.worker.poll_once()
    h.send("câu hai")
    h.worker.poll_once()
    assert h.core.histories == [[], ["câu một"]]


@pytest.mark.parametrize("second", [
    dict(sender=OTHER, conversation="trip-1"),
    dict(sender=PEER, conversation="trip-2"),
])
def test_other_sender_or_conversation_never_sees_the_history(second):
    h = Harness(Core())
    h.send("câu một")
    h.worker.poll_once()
    h.send("câu hai", **second)
    h.worker.poll_once()
    assert h.core.histories == [[], []]


@pytest.mark.parametrize("fields,code", [
    (dict(conversation=None), "invalid_conversation"),
    (dict(conversation="  "), "invalid_conversation"),
    (dict(question=""), "invalid_payload"),
    (dict(via=[AGENT_ID]), "routing_loop"),
])
def test_bad_request_gets_an_error_without_calling_the_agent(fields, code):
    h = Harness(Core())
    request = h.send(**fields)
    h.worker.poll_once()
    reply, = h.replies()
    assert RESPONSE.validate_python(reply.payload).error.code == code
    assert h.core.histories == []
    assert h.broker.is_delivered(request.message_id)


@pytest.mark.parametrize("type", ["response", "final"])
def test_non_requests_are_acked_without_an_answer(type):
    h = Harness(Core())
    message = h.send(type=type)
    h.worker.poll_once()
    assert h.replies() == [] and h.core.histories == []
    assert h.broker.is_delivered(message.message_id)


def test_model_failure_is_retried_and_then_answered_once():
    h = Harness(Core(ModelError("offline")))
    request = h.send()
    h.worker.poll_once()
    assert h.replies() == [] and not h.broker.is_delivered(request.message_id)

    h.clock.now += 5
    h.worker.poll_once()
    reply, = h.replies()
    assert reply.payload["status"] == "ok"
    assert h.core.histories == [[], []]


def test_repeated_failure_ends_with_a_retryable_service_unavailable():
    h = Harness(Core(*[ModelError("key sk-secret leaked")] * 3))
    request = h.send()
    for _ in range(3):
        h.worker.poll_once()
        h.clock.now += 5
    reply, = h.replies()
    error = RESPONSE.validate_python(reply.payload).error
    assert error.code == "service_unavailable" and error.retryable
    assert "sk-secret" not in str(reply.payload)
    assert h.broker.is_delivered(request.message_id)


def test_error_reply_is_only_for_requests():
    message = Envelope.new(sender=PEER, recipient=AGENT_ID, type="response", payload={})
    assert service_unavailable_reply(message, RuntimeError()) == []


def test_redelivered_request_is_not_asked_twice():
    h = Harness(Core())
    request = h.send()
    h.worker.poll_once()
    h.worker.process(request)
    assert len(h.core.histories) == 1 and len(h.replies()) == 1
