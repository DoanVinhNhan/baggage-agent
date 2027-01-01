"""Ask the real Agent one question through the in-memory Broker.

Uses the real worker, handler, knowledge store and language model; only the
Broker is fake, so nothing reaches other teams. Each run calls the model and
may cost money. Needs OPENROUTER_API_KEY or GEMINI_API_KEY in .env.

Run from the repo root:
    python scripts/dev/try_broker_agent.py "Pin dự phòng 20000 mAh để hành lý nào?"
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from types import SimpleNamespace

from dotenv import load_dotenv

from flight_baggage_agent.application.ports.baggage import AGENT_ID, Capability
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
from flight_baggage_agent.interfaces.cli.assistant import build_assistant
from flight_baggage_agent.interfaces.cli.retrieval import agent_backend

PEER = "local_test_agent"
ATTEMPTS = 2


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("question")
    parser.add_argument("--capability", choices=[c.value for c in Capability],
                        default=Capability.AGENT.value)
    args = parser.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    load_dotenv(override=False)
    logging.basicConfig(level="INFO", format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel("WARNING")

    try:
        assistant = build_assistant(
            agent_backend(SimpleNamespace(backend="bm25", pipeline="parallel"))
        )
    except (ModelError, OSError, ValueError) as err:
        print(f"Cannot start the Agent: {err}", file=sys.stderr)
        return 2

    broker = InMemoryBroker(redelivery_delay=0)
    broker.register(AGENT_ID, PEER)
    worker = BrokerWorker(
        client=InMemoryBrokerClient(broker, AGENT_ID),
        handler=AssistantHandler(assistant, InMemorySessionStore()),
        store=InMemoryMessageStore(),
        max_handler_attempts=ATTEMPTS,
        error_reply=service_unavailable_reply,
    )
    request = Envelope.new(
        sender=PEER,
        recipient=AGENT_ID,
        type="request",
        payload={"contract_version": "1.0.0", "capability": args.capability,
                 "question": args.question},
        conversation_id="local-test",
    )
    InMemoryBrokerClient(broker, PEER).send(request)
    for _ in range(ATTEMPTS):
        worker.poll_once()
        if broker.is_delivered(request.message_id):
            break

    for reply in broker.sent_by(AGENT_ID):
        print(json.dumps(reply.to_wire(), ensure_ascii=False, indent=2))
    print("ACK:", "success" if broker.is_delivered(request.message_id) else "missing")
    return 0 if any(r.payload["status"] != "error" for r in broker.sent_by(AGENT_ID)) else 1


if __name__ == "__main__":
    sys.exit(main())
