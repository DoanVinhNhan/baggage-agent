"""Contract v0 checks: schema files in sync with models, examples valid."""

import json
import re
import sys
from pathlib import Path

import pytest

from flight_baggage_agent.application.ports.broker import Envelope
from flight_baggage_agent.interfaces.contracts.v0 import (
    CAPABILITY_OPERATIONS,
    CONTRACT_VERSION,
    RequestPayload,
    ResponsePayload,
    is_supported_version,
)

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_DIR = ROOT / "contracts" / "v0"
EXAMPLES = sorted((CONTRACT_DIR / "examples").glob("*.json"))

sys.path.insert(0, str(ROOT / "scripts" / "dev"))
from export_contract_schema import build_schemas, render  # noqa: E402


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("filename", ["request.schema.json", "response.schema.json"])
def test_schema_files_match_models(filename):
    expected = render(build_schemas()[filename])
    actual = (CONTRACT_DIR / filename).read_text(encoding="utf-8")
    assert actual == expected, "run: python scripts/dev/export_contract_schema.py"


def test_examples_exist():
    names = {p.name for p in EXAMPLES}
    assert any(n.startswith("request-") for n in names)
    assert any(n.startswith("response-error-") for n in names)


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.name)
def test_example_is_valid_envelope_and_payload(path):
    data = load(path)
    envelope = Envelope.from_wire(data)

    assert envelope.type in ("request", "response")
    if path.name.startswith("request-"):
        assert envelope.type == "request"
        payload = RequestPayload.model_validate(envelope.payload)
        assert envelope.recipient == "team_2_baggage"
    else:
        assert envelope.type == "response"
        assert envelope.reply_to
        payload = ResponsePayload.model_validate(envelope.payload)
        assert envelope.sender == "team_2_baggage"
        if path.name.startswith("response-error-"):
            assert payload.status == "error"
        else:
            assert payload.status == "ok"
    assert payload.contract_version == CONTRACT_VERSION


def test_followup_answers_reference_asked_question():
    question = load(CONTRACT_DIR / "examples" / "response-insufficient-information.json")
    followup = load(CONTRACT_DIR / "examples" / "request-followup-answer.json")

    asked = question["payload"]["result"]["next_question"]["question_id"]
    answered = [a["question_id"] for a in followup["payload"]["answers"]]
    assert asked in answered
    assert followup["conversation_id"] == question["conversation_id"]


def test_capabilities_match_archived_specification():
    card = (CONTRACT_DIR / "README.md").read_text(encoding="utf-8")
    table = card.split("## 2. Operation và capability")[1].split("## 3.")[0]
    archived = dict(re.findall(r"^\| `(baggage_[a-z_]+)` \| `([a-z_]+)`", table, re.M))
    assert CAPABILITY_OPERATIONS == archived


def test_operations_are_unique():
    assert len(set(CAPABILITY_OPERATIONS.values())) == len(CAPABILITY_OPERATIONS)


@pytest.mark.parametrize(
    "version,ok",
    [("0.1.0", True), ("0.1.7", True), ("0.2.0", False), ("1.0.0", False), ("0.1", False), ("", False)],
)
def test_version_compatibility_rule(version, ok):
    assert is_supported_version(version) is ok


def test_error_response_requires_error_body():
    with pytest.raises(ValueError):
        ResponsePayload.model_validate({"contract_version": "0.1.0", "status": "error"})
    with pytest.raises(ValueError):
        ResponsePayload.model_validate({"contract_version": "0.1.0", "status": "ok"})


def test_unknown_fields_are_ignored():
    data = load(CONTRACT_DIR / "examples" / "request-check-cabin-item.json")["payload"]
    data["future_field"] = {"x": 1}
    data["input"]["another_new_field"] = True

    RequestPayload.model_validate(data)
