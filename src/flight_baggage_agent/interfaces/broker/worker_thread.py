"""Run a BrokerWorker in a background thread of the API process (ADR-001)."""

from __future__ import annotations

import logging
import threading

from flight_baggage_agent.interfaces.broker.worker import BrokerWorker

logger = logging.getLogger(__name__)


class WorkerThread:
    def __init__(self, worker: BrokerWorker, *, stop_timeout: float = 25.0) -> None:
        # The default outlasts one 20 s long poll.
        self._worker = worker
        self._stop_timeout = stop_timeout
        self._stop = threading.Event()
        # Daemon: a handler stuck in a model call must not block process exit.
        # Its message was not ACKed, so the Broker delivers it again.
        self._thread = threading.Thread(target=self._run, name="broker-worker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(self._stop_timeout)
        if self._thread.is_alive():
            logger.warning("broker worker still busy after %.1f s; exiting", self._stop_timeout)

    def is_ready(self) -> bool:
        return self._thread.is_alive() and self._worker.is_ready()

    def _run(self) -> None:
        try:
            self._worker.run_forever(self._stop)
        except Exception as err:
            # The thread ends here, so is_ready() and /health report it.
            logger.error("broker worker thread ended: %s", type(err).__name__)
