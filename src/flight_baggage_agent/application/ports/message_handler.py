"""Port for business handling of one Broker message.

The handler is pure business logic: it receives a validated envelope and
returns the envelopes to send back (usually one ``response``/``final``).
It must not send, ACK or deduplicate: the Broker worker does that.

Raise an exception only for unexpected failures (the worker retries and
eventually gives up). Business outcomes such as "not allowed" or "missing
information" are normal responses, not exceptions.
"""

from __future__ import annotations

from typing import Protocol

from flight_baggage_agent.application.ports.broker import Envelope


class MessageHandler(Protocol):
    def handle(self, envelope: Envelope) -> list[Envelope]: ...
