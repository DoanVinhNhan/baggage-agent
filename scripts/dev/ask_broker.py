"""Send one question to the running Agent through the real Broker and print the reply.

Start apps/api/main.py first. The question travels unencrypted while the Broker
is plain HTTP, and the Agent calls the model: use test data only.

Run from the repo root:
    python scripts/dev/ask_broker.py "7 kg trừ 6,2 kg còn bao nhiêu?" --capability baggage_allowance
Repeat --conversation with the printed ID to ask a follow-up question.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid

import httpx

from flight_baggage_agent.application.ports.baggage import Capability
from flight_baggage_agent.application.ports.broker import BrokerError, Envelope
from flight_baggage_agent.infrastructure.broker import HttpBrokerClient
from flight_baggage_agent.infrastructure.settings import load_settings

# A separate mailbox, so this script never takes messages meant for the Agent.
SENDER = "team_2_baggage_devtest"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("question")
    parser.add_argument("--capability", default=Capability.AGENT.value,
                        help="One of the v1 capabilities; another value tests the error reply.")
    parser.add_argument("--conversation", default=None)
    parser.add_argument("--timeout", type=int, default=300, help="Seconds to wait for the reply.")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

    settings = load_settings()
    if settings.broker_url is None or settings.broker_url.scheme != "http":
        print("This script only supports the http Broker without JWT.", file=sys.stderr)
        return 2

    request = Envelope.new(
        sender=SENDER,
        recipient=settings.agent_id,
        type="request",
        payload={"contract_version": "1.0.0", "capability": args.capability,
                 "question": args.question},
        conversation_id=args.conversation or f"devtest-{uuid.uuid4()}",
    )
    print(f"message_id={request.message_id} conversation={request.conversation_id} "
          f"trace_id={request.trace_id}")
    started = time.monotonic()
    with httpx.Client() as http:
        broker = HttpBrokerClient(http=http, base_url=str(settings.broker_url), agent_id=SENDER,
                                  user_agent=settings.http_user_agent)
        try:
            broker.send(request)
            while time.monotonic() - started < args.timeout:
                for message in broker.receive(wait_seconds=10):
                    broker.ack(message.message_id)
                    if message.reply_to != request.message_id:
                        continue  # reply to an earlier run
                    print(json.dumps(message.to_wire(), ensure_ascii=False, indent=2))
                    print(f"trace kept: {message.trace_id == request.trace_id}; "
                          f"{time.monotonic() - started:.1f} s")
                    return 0
        except BrokerError as err:
            print(f"{type(err).__name__}: {err}", file=sys.stderr)
            return 1
    print("No reply. Is apps/api/main.py running?", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
