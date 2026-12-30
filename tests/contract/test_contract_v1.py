import json
from pathlib import Path

import pytest

from flight_baggage_agent.application.ports.baggage import AGENT_ID, Capability
from flight_baggage_agent.interfaces.contracts.v1 import (
    CONTRACT_VERSION, RESPONSE, RequestPayload, parse_request,
)
from scripts.dev.export_contract_v1 import schemas

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "contracts/v1"


def test_schema_and_card_publish_exactly_the_supported_services():
    codes = ["baggage_agent", "baggage_check", "baggage_allowance", "baggage_packing_advice"]
    assert list(Capability) == codes
    card = (ROOT / "ops/registry/agent-card.md").read_text(encoding="utf-8")
    assert f"| Capabilities | `{', '.join(codes)}` |" in card
    for name, schema in schemas():
        assert json.loads((DOCS / name).read_text(encoding="utf-8")) == schema
        assert schema["$defs"]["Capability"]["enum"] == codes


def test_examples_include_all_services_and_a_correlated_followup():
    messages = {}
    capabilities = set()
    for path in (DOCS / "examples").glob("*.json"):
        row = json.loads(path.read_text(encoding="utf-8"))
        assert row["message_id"] not in messages
        messages[row["message_id"]] = row
        if row["type"] == "request":
            assert row["to"] == AGENT_ID
            capabilities.add(RequestPayload.model_validate(row["payload"]).capability)
        else:
            assert row["type"] == "response" and row["from"] == AGENT_ID
            RESPONSE.validate_python(row["payload"])
    assert capabilities == set(Capability)
    followup, = [r for r in messages.values() if r["type"] == "request" and "reply_to" in r]
    answer = messages[followup["reply_to"]]
    initial = messages[answer["reply_to"]]
    assert initial["conversation_id"] == answer["conversation_id"] == followup["conversation_id"]
    assert answer["payload"]["status"] == "needs_information"


@pytest.mark.parametrize("changes,code", [
    ({"question": "   "}, "invalid_payload"),
    ({"question": "x" * 12000, "context": "y"}, "invalid_payload"),
    ({"operation": "detect_items"}, "invalid_payload"),
    ({"contract_version": "0.1.0"}, "unsupported_contract_version"),
    ({"capability": "baggage_policy_sources"}, "unsupported_capability"),
    ({"via": ["a", "a"]}, "routing_loop"),
    ({"via": ["a", AGENT_ID]}, "routing_loop"),
])
def test_reject_invalid_request_without_echoing_input(changes, code):
    payload = dict(contract_version=CONTRACT_VERSION, capability="baggage_check", question="private")
    result = parse_request(payload | changes, "caller")
    assert result.error.code == code and not result.error.retryable
    assert "private" not in result.model_dump_json()
