"""Broker Pull worker: receive -> dedup -> handle -> send replies -> ACK.

Guarantees (integration-guide.md, Broker guide 2026-11-23):

- ACK only after processing finished: replies sent, or the failure recorded.
- message_id is the idempotency key. A redelivered message is never handled
  twice: if already DONE it is only ACKed again; if HANDLED but replies were
  not all sent, the *stored* replies are resent (Broker answers
  duplicate=true) instead of running the handler again.
- Handler exception -> ACK "failed" so the Broker redelivers (~5 s). After
  ``max_handler_attempts`` the message is given up: an optional error reply
  is sent and the message is ACKed "success" to stop the redelivery loop
  (the Broker has no dead-letter queue yet).
- receive failures (network, 5xx, 401 after one token refresh) -> reconnect
  with exponential backoff; the worker reports not-ready after
  ``unhealthy_after`` consecutive failures. 403/400 on receive is a
  configuration error and stops the worker.
- With ``request_threads`` > 0 each request runs in its own thread, so replies
  from other agents are still received while a request waits for them. Turns of
  one conversation never overlap. A request that cannot start yet is not ACKed;
  the Broker delivers it again.
- Logs carry message_id, trace_id, sender, type, outcome and duration, plus the
  reason the Agent gave for a failure; never payloads, tokens or secrets.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from enum import Enum

from flight_baggage_agent.application.ports.broker import (
    AckStatus,
    BrokerClient,
    BrokerError,
    BrokerForbiddenError,
    BrokerRejectedError,
    BrokerUnauthorizedError,
    BrokerUnavailableError,
    Envelope,
    MessageConflictError,
    UnknownMessageError,
)
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.application.ports.message_handler import MessageHandler
from flight_baggage_agent.application.ports.message_store import (
    MessageState,
    ProcessedMessageStore,
)
from flight_baggage_agent.application.queries.agent_sources import redact

logger = logging.getLogger(__name__)

ErrorReplyFactory = Callable[[Envelope, Exception], list[Envelope]]


class WorkerFatalError(Exception):
    """Configuration error that retrying cannot fix (e.g. 403 on receive)."""


class Outcome(str, Enum):
    DONE = "done"
    DUPLICATE_DONE = "duplicate_done"
    DUPLICATE_IN_PROGRESS = "duplicate_in_progress"
    HANDLER_FAILED_RETRY = "handler_failed_retry"
    GAVE_UP = "gave_up"
    SEND_FAILED_RETRY = "send_failed_retry"
    ACK_FAILED = "ack_failed"


class BrokerWorker:
    def __init__(
        self,
        *,
        client: BrokerClient,
        handler: MessageHandler,
        store: ProcessedMessageStore,
        wait_seconds: int = 20,
        batch_limit: int = 10,
        max_handler_attempts: int = 3,
        error_reply: ErrorReplyFactory | None = None,
        initial_backoff: float = 1.0,
        max_backoff: float = 30.0,
        unhealthy_after: int = 3,
        request_threads: int = 0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_handler_attempts < 1:
            raise ValueError("max_handler_attempts must be >= 1")
        self._client = client
        self._handler = handler
        self._store = store
        self._wait_seconds = wait_seconds
        self._batch_limit = batch_limit
        self._max_handler_attempts = max_handler_attempts
        self._error_reply = error_reply
        self._initial_backoff = initial_backoff
        self._max_backoff = max_backoff
        self._unhealthy_after = unhealthy_after
        self._clock = clock
        self._request_threads = request_threads

        self._running_lock = threading.Lock()
        # one entry per running request: conversation key -> thread
        self._running: dict[tuple[str, str], threading.Thread] = {}
        self._consecutive_failures = 0
        self._next_backoff = initial_backoff

    # -- lifecycle ------------------------------------------------------------

    def run_forever(self, stop: threading.Event) -> None:
        logger.info("broker worker started for agent %s", self._client.agent_id)
        while not stop.is_set():
            try:
                self.poll_once()
            except WorkerFatalError:
                logger.error("broker worker stopped: configuration error")
                raise
            except Exception as err:  # keep the worker alive; reconnect later
                delay = self._backoff_delay()
                logger.warning(
                    "broker receive failed (%s); reconnecting in %.1f s",
                    _describe(err),
                    delay,
                )
                stop.wait(delay)
        self._join_requests()
        logger.info("broker worker stopped")

    def is_ready(self) -> bool:
        return self._consecutive_failures < self._unhealthy_after

    def poll_once(self) -> int:
        """One receive call; process every message in the batch."""
        try:
            batch = self._client.receive(wait_seconds=self._wait_seconds, limit=self._batch_limit)
        except (BrokerForbiddenError, BrokerRejectedError) as err:
            raise WorkerFatalError(_describe(err)) from None
        except Exception:
            self._consecutive_failures += 1
            raise
        self._consecutive_failures = 0
        self._next_backoff = self._initial_backoff
        for envelope in batch:
            if self._request_threads > 0 and envelope.type == "request":
                self._start_request(envelope)
            else:
                self.process(envelope)
        return len(batch)

    # -- concurrent requests ----------------------------------------------------

    def _start_request(self, envelope: Envelope) -> None:
        key = (envelope.sender, envelope.conversation_id or envelope.message_id)
        # Daemon: a request stuck in a model call must not block process exit.
        thread = threading.Thread(
            target=self._run_request, args=(key, envelope), name="broker-request", daemon=True
        )
        with self._running_lock:
            if key in self._running or len(self._running) >= self._request_threads:
                logger.debug("busy; leaving message_id=%s to redelivery", envelope.message_id)
                return
            self._running[key] = thread
        thread.start()

    def _run_request(self, key: tuple[str, str], envelope: Envelope) -> None:
        try:
            self.process(envelope)
        except Exception as err:  # not ACKed: the Broker delivers it again
            logger.error("request %s failed: %s", envelope.message_id, type(err).__name__)
        finally:
            with self._running_lock:
                del self._running[key]

    def _join_requests(self) -> None:
        with self._running_lock:
            running = list(self._running.values())
        for thread in running:
            thread.join()

    # -- per message ------------------------------------------------------------

    def process(self, envelope: Envelope) -> Outcome:
        started = self._clock()
        outcome = self._process(envelope)
        logger.info(
            "broker message processed: message_id=%s trace_id=%s from=%s type=%s "
            "outcome=%s duration_ms=%d",
            envelope.message_id,
            envelope.trace_id,
            envelope.sender,
            envelope.type,
            outcome.value,
            int((self._clock() - started) * 1000),
        )
        return outcome

    def _process(self, envelope: Envelope) -> Outcome:
        message_id = envelope.message_id
        record = self._store.get(message_id)

        if record is not None and record.state is MessageState.DONE:
            self._ack(envelope, "success")
            return Outcome.DUPLICATE_DONE
        if record is not None and record.state is MessageState.HANDLED:
            return self._deliver(envelope, list(record.outputs))
        if not self._store.try_start(message_id):
            # Another path owns it and will ACK when finished.
            return Outcome.DUPLICATE_IN_PROGRESS

        try:
            outputs = list(self._handler.handle(envelope))
            self._validate_outputs(outputs)
        except Exception as err:
            failures = self._store.record_failure(message_id)
            logger.warning(
                "handler failed for message_id=%s trace_id=%s (attempt %d/%d): %s",
                message_id,
                envelope.trace_id,
                failures,
                self._max_handler_attempts,
                _describe_failure(err),
            )
            if failures < self._max_handler_attempts:
                self._ack(envelope, "failed")
                return Outcome.HANDLER_FAILED_RETRY
            logger.error(
                "giving up message_id=%s trace_id=%s after %d attempts",
                message_id,
                envelope.trace_id,
                failures,
            )
            outputs = self._error_outputs(envelope, err)
            self._store.save_outputs(message_id, outputs)
            outcome = self._deliver(envelope, outputs)
            return Outcome.GAVE_UP if outcome is Outcome.DONE else outcome

        self._store.save_outputs(message_id, outputs)
        return self._deliver(envelope, outputs)

    def _deliver(self, envelope: Envelope, outputs: list[Envelope]) -> Outcome:
        for output in outputs:
            try:
                self._client.send(output)
            except (BrokerUnavailableError, BrokerUnauthorizedError) as err:
                # Transient: ask the Broker to redeliver; stored outputs will be
                # resent unchanged, so the Broker deduplicates what got through.
                logger.warning(
                    "sending reply %s failed (%s); requesting redelivery of %s",
                    output.message_id,
                    _describe(err),
                    envelope.message_id,
                )
                self._ack(envelope, "failed")
                return Outcome.SEND_FAILED_RETRY
            except MessageConflictError:
                logger.warning("reply %s already sent with other content", output.message_id)
            except BrokerError as err:
                # Permanent (recipient gone, rejected, forbidden): retrying the
                # original message would loop forever.
                logger.error("reply %s not deliverable: %s", output.message_id, _describe(err))

        self._store.mark_done(envelope.message_id)
        if not self._ack(envelope, "success"):
            return Outcome.ACK_FAILED
        return Outcome.DONE

    def _ack(self, envelope: Envelope, status: AckStatus) -> bool:
        try:
            self._client.ack(envelope.message_id, status)
        except UnknownMessageError:
            # Already removed at the Broker: nothing left to acknowledge.
            return True
        except BrokerError as err:
            # The Broker redelivers un-ACKed messages; dedup handles the rest.
            logger.warning(
                "ACK %s for %s failed: %s", status, envelope.message_id, _describe(err)
            )
            return False
        return True

    def _validate_outputs(self, outputs: list[Envelope]) -> None:
        for output in outputs:
            if not isinstance(output, Envelope):
                raise TypeError("handler must return Envelope objects")
            if output.sender != self._client.agent_id:
                raise ValueError("reply sender must be this agent's agent_id")

    def _error_outputs(self, envelope: Envelope, err: Exception) -> list[Envelope]:
        if self._error_reply is None:
            return []
        try:
            outputs = list(self._error_reply(envelope, err))
            self._validate_outputs(outputs)
        except Exception as reply_err:
            logger.error("error reply factory failed: %s", type(reply_err).__name__)
            return []
        return outputs

    def _backoff_delay(self) -> float:
        delay = self._next_backoff
        self._next_backoff = min(self._next_backoff * 2, self._max_backoff)
        return delay


def _describe_failure(err: Exception) -> str:
    # The Agent rejects a bad model answer with a plain ValueError. Any other error
    # text, including ValueError subclasses, may quote the message being handled.
    if isinstance(err, ModelError) or type(err) is ValueError:
        return redact(_describe(err))[:300]
    return type(err).__name__


def _describe(err: Exception) -> str:
    text = str(err)
    return f"{type(err).__name__}: {text}" if text else type(err).__name__
