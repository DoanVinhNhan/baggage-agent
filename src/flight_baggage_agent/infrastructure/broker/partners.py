"""``Partners`` port over the Registry (discovery) and the Broker (question and reply).

``query`` sends one request and blocks until the worker hands the reply to
``deliver``. The worker must therefore keep receiving while a request is being
handled: run it with ``request_threads`` > 0.

Every team defines its own payload, so an agent is offered only when its
``PartnerFormat`` is known. Nothing is sent in a guessed format.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from flight_baggage_agent.application.ports.broker import (
    BrokerClient,
    BrokerError,
    Envelope,
    utc_now_iso,
)
from flight_baggage_agent.application.ports.partners import Endpoint, Health, Reply, Request
from flight_baggage_agent.infrastructure.registry import OnlineAgent

logger = logging.getLogger(__name__)

# The Registry's own lease. Counted from now, so a wrong local clock cannot hide a partner.
LEASE = timedelta(seconds=30)


@dataclass(frozen=True)
class PartnerFormat:
    """How one team's agent wants to be asked and how it answers.

    ``encode(capability, question)`` returns the request payload.
    ``decode(payload)`` returns the answer text and raises ValueError, KeyError
    or TypeError when the payload is an error or has another shape.
    """

    capabilities: frozenset[str]
    encode: Callable[[str, str], dict[str, Any]]
    decode: Callable[[dict[str, Any]], str]


class Directory(Protocol):
    def online(self) -> tuple[OnlineAgent, ...]: ...


@dataclass
class _Waiting:
    request: Envelope
    answered: threading.Event = field(default_factory=threading.Event)
    answer: Envelope | None = None


class BrokerPartners:
    def __init__(
        self,
        *,
        client: BrokerClient,
        directory: Directory,
        formats: Mapping[str, PartnerFormat],
        timeout_seconds: float = 60.0,
    ) -> None:
        self._client = client
        self._directory = directory
        self._formats = dict(formats)
        self._timeout = timeout_seconds
        self._lock = threading.Lock()
        self._waiting: dict[str, _Waiting] = {}

    def health(self) -> tuple[Health, ...]:
        expires_at = datetime.now(timezone.utc) + LEASE
        return tuple(
            Health(
                endpoint=Endpoint(agent_id=agent.agent_id, capability=capability),
                online=True,
                healthy=True,
                expires_at=expires_at,
            )
            for agent in self._directory.online()
            if agent.agent_id in self._formats
            for capability in agent.capabilities
            if capability in self._formats[agent.agent_id].capabilities
        )

    def query(self, endpoint: Endpoint, request: Request) -> Reply:
        partner = self._formats.get(endpoint.agent_id)
        if partner is None or endpoint.capability not in partner.capabilities:
            raise ValueError(f"no known format for {endpoint.agent_id}/{endpoint.capability}")
        envelope = Envelope(
            message_id=request.message_id,
            timestamp=utc_now_iso(),
            sender=self._client.agent_id,
            recipient=endpoint.agent_id,
            type="request",
            payload=partner.encode(endpoint.capability, request.question),
            conversation_id=request.conversation_id,
            reply_to=request.reply_to,
            trace_id=request.trace_id,
        )
        started = time.monotonic()
        outcome = "invalid_reply"
        try:
            answer = self._exchange(envelope)
            reply = Reply(
                endpoint=endpoint,
                conversation_id=request.conversation_id,
                message_id=answer.message_id,
                trace_id=request.trace_id,
                reply_to=request.message_id,
                text=_decode(partner, answer.payload),
            )
            outcome = "ok"
            return reply
        except TimeoutError:
            outcome = "timeout"
            raise
        except ConnectionError as err:
            outcome = f"send_failed ({err})"
            raise
        finally:
            logger.info(
                "partner asked: message_id=%s trace_id=%s to=%s capability=%s outcome=%s "
                "duration_ms=%d",
                envelope.message_id,
                envelope.trace_id,
                endpoint.agent_id,
                endpoint.capability,
                outcome,
                int((time.monotonic() - started) * 1000),
            )

    def deliver(self, envelope: Envelope) -> bool:
        """Hand a received message to the waiting query. False when nobody waits for it."""
        with self._lock:
            waiting = self._waiting.get(envelope.reply_to or "")
            accepted = (
                waiting is not None
                and waiting.answer is None
                and envelope.sender == waiting.request.recipient
                and envelope.conversation_id in (None, waiting.request.conversation_id)
            )
            if accepted:
                waiting.answer = envelope
                waiting.answered.set()
        if not accepted:
            logger.info(
                "ignoring reply %s from %s: no matching question is waiting",
                envelope.message_id,
                envelope.sender,
            )
        return accepted

    def _exchange(self, envelope: Envelope) -> Envelope:
        waiting = _Waiting(envelope)
        with self._lock:  # before sending: the reply can arrive before send() returns
            self._waiting[envelope.message_id] = waiting
        try:
            try:
                self._client.send(envelope)
            except BrokerError as err:
                raise ConnectionError(type(err).__name__) from None
            waiting.answered.wait(self._timeout)
        finally:
            with self._lock:
                del self._waiting[envelope.message_id]
        if waiting.answer is None:
            raise TimeoutError(f"{envelope.recipient} did not reply in {self._timeout:g} s")
        return waiting.answer


def _decode(partner: PartnerFormat, payload: dict[str, Any]) -> str:
    try:
        text = partner.decode(payload)
    except (LookupError, TypeError, AttributeError):
        text = None
    if not isinstance(text, str) or not text.strip():
        raise ValueError("partner reply has an unexpected shape")
    return text
