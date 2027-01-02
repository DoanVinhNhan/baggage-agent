"""Partners over the Broker: who is offered, how a question travels, which reply counts."""

import logging
import threading
from datetime import datetime, timezone

import pytest

from flight_baggage_agent.application.ports.broker import BrokerUnavailableError, Envelope
from flight_baggage_agent.application.ports.partners import Endpoint, Request
from flight_baggage_agent.infrastructure.broker import (
    BrokerPartners, InMemoryBroker, InMemoryBrokerClient, PartnerFormat,
)
from flight_baggage_agent.infrastructure.registry import OnlineAgent

ME, WEATHER = "team_2_baggage", "team_13_weather_agent"
ENDPOINT = Endpoint(agent_id=WEATHER, capability="forecast")
FORMAT = PartnerFormat(
    capabilities=frozenset({"forecast"}),
    encode=lambda capability, question: {"capability": capability, "q": question},
    decode=lambda payload: payload["text"],
)


class Directory:
    def __init__(self, *agents):
        self.agents = agents

    def online(self):
        return self.agents


class Peer:
    """Replies as soon as the question is sent, through the worker's ``deliver`` path."""

    def __init__(self, *build, formats=None, timeout=1.0):
        self.build = build
        self.broker = InMemoryBroker()
        self.broker.register(ME, WEATHER)
        peer = self

        class Client(InMemoryBrokerClient):
            def send(self, envelope):
                result = super().send(envelope)
                threading.Thread(target=peer.answer, args=(envelope,), daemon=True).start()
                return result

        self.partners = BrokerPartners(
            client=Client(self.broker, ME), timeout_seconds=timeout,
            directory=Directory(OnlineAgent(WEATHER, ("forecast", "current_weather")),
                                OnlineAgent("team_08_food", ("suggest_dish",))),
            formats={WEATHER: FORMAT} if formats is None else formats)
        self.accepted = []

    def answer(self, envelope):
        for build in self.build:
            self.accepted.append(self.partners.deliver(build(envelope)))


def request(**fields):
    return Request(conversation_id="c-1", trace_id="t-1", service="weather",
                   question="Hà Nội mưa không?", **fields)


def reply(**changes):
    def build(envelope):
        answer = envelope.reply(payload=changes.pop("payload", {"text": "Có mưa."}))
        return Envelope(**{**vars(answer), **changes})
    return build


def test_only_agents_and_capabilities_with_a_known_format_are_offered():
    health, = Peer().partners.health()
    assert health.endpoint == ENDPOINT and health.ready(datetime.now(timezone.utc))
    assert Peer(formats={}).partners.health() == ()


def test_question_is_sent_in_the_partner_format_and_the_reply_is_returned():
    peer = Peer(reply(message_id="r-1"))
    question = request(reply_to="previous-reply")
    answer = peer.partners.query(ENDPOINT, question)

    sent, = peer.broker.sent_by(ME)
    assert (sent.message_id, sent.recipient, sent.type) == (question.message_id, WEATHER, "request")
    assert (sent.conversation_id, sent.trace_id, sent.reply_to) == ("c-1", "t-1", "previous-reply")
    assert sent.payload == {"capability": "forecast", "q": "Hà Nội mưa không?"}
    assert (answer.text, answer.message_id, answer.reply_to) == ("Có mưa.", "r-1", question.message_id)
    assert (answer.endpoint, answer.conversation_id, answer.trace_id) == (ENDPOINT, "c-1", "t-1")
    assert not answer.simulated


def test_partner_may_omit_the_conversation_or_send_final():
    peer = Peer(reply(conversation_id=None, type="final", trace_id=None))
    assert peer.partners.query(ENDPOINT, request()).text == "Có mưa."


@pytest.mark.parametrize("wrong", [
    dict(sender="intruder"), dict(reply_to="other"), dict(reply_to=None),
    dict(conversation_id="someone-else"),
])
def test_reply_that_does_not_match_is_ignored(wrong):
    peer = Peer(reply(payload={"text": "giả"}, **wrong), reply())
    assert peer.partners.query(ENDPOINT, request()).text == "Có mưa."
    assert peer.accepted == [False, True]


def test_no_reply_times_out_and_a_late_reply_is_ignored():
    peer = Peer(timeout=0.02)
    with pytest.raises(TimeoutError):
        peer.partners.query(ENDPOINT, request())
    sent, = peer.broker.sent_by(ME)
    assert peer.partners.deliver(reply()(sent)) is False


def test_send_failure_is_an_os_error():
    peer = Peer()
    peer.broker.inject_failure("send", BrokerUnavailableError("down"))
    with pytest.raises(ConnectionError):
        peer.partners.query(ENDPOINT, request())


@pytest.mark.parametrize("payload", [{}, {"text": 5}, {"text": "  "}, {"text": "x" * 12001}])
def test_reply_outside_the_partner_format_is_a_value_error(payload):
    with pytest.raises(ValueError):
        Peer(reply(payload=payload)).partners.query(ENDPOINT, request())


def test_endpoint_without_a_format_is_refused_before_sending():
    peer = Peer()
    with pytest.raises(ValueError):
        peer.partners.query(Endpoint(agent_id=WEATHER, capability="current_weather"), request())
    assert peer.broker.sent_by(ME) == []


def test_log_has_ids_and_outcome_but_no_text(caplog):
    caplog.set_level(logging.DEBUG)
    question = request()
    Peer(reply()).partners.query(ENDPOINT, question)
    assert question.message_id in caplog.text and WEATHER in caplog.text
    assert "mưa" not in caplog.text
