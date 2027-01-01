import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from flight_baggage_agent.domain.decisions.result import AgentOutput, CheckResult
from flight_baggage_agent.domain.decisions.status import DecisionStatus
from flight_baggage_agent.domain.models.intent import Intent
from flight_baggage_agent.domain.rules.model import Rule

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "domain"


def example(name):
    return json.loads((FIXTURES / "decisions" / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("intent", list(Intent))
def test_fixture_for_each_check_round_trips(intent):
    name = intent.value.removeprefix("check_").replace("_", "-")
    out = AgentOutput.model_validate(example(name))
    assert out.normalized_input.intent == intent and out.synthetic
    assert AgentOutput.model_validate_json(out.model_dump_json()) == out
    assert out.model_dump(mode="json")["normalized_input"]["intent"] == intent.value


def test_rule_fixture_links_to_example_evidence():
    rule = Rule.model_validate_json((FIXTURES / "rules/sample-rule.json").read_bytes())
    output = AgentOutput.model_validate(example("checked-item"))
    assert set(rule.evidence_ids) <= {e.evidence_id for e in output.evidence}
    assert rule.decision == output.overall_decision.status
    assert rule.scope.baggage_type == output.normalized_input.intent.baggage_type


def test_prohibition_does_not_hide_an_independent_question():
    result = AgentOutput.model_validate(example("cabin-baggage"))
    assert result.overall_decision.status == "prohibited"
    assert result.processing_status == "needs_information"
    assert result.next_question.item_id == result.item_results[0].item_id
    assert result.item_results[1].violations[0].item_id == "keo-1"
    assert result.normalized_input.items[0].battery.capacity_mah.value == 20000
    assert result.normalized_input.items[1].sharp.blade_length_cm.value == 8


@pytest.mark.parametrize(
    "status",
    [
        "allowed",
        "conditional",
        "prohibited",
        "airline_approval_required",
    ],
)
def test_missing_evidence(status):
    with pytest.raises(ValidationError, match="requires evidence"):
        CheckResult(status=status, reason="Test")


def test_approval_is_a_completed_answer():
    data = example("checked-item")
    for check in [data["overall_decision"], *data["item_results"]]:
        check["status"] = "airline_approval_required"
    output = AgentOutput.model_validate(data)
    assert output.overall_decision.status == DecisionStatus.AIRLINE_APPROVAL_REQUIRED
    assert output.processing_status == "completed"


def test_completed_single_item_needs_no_baggage_allowance():
    data = example("checked-item")
    for result in (data["overall_decision"], data["item_results"][0]):
        result.update(status="allowed", conditions=[])
    assert AgentOutput.model_validate(data).baggage_results == ()
    data["item_results"][0]["status"] = "airline_approval_required"
    with pytest.raises(ValidationError, match="contradicts a supporting check"):
        AgentOutput.model_validate(data)


def test_completed_prohibition_is_independent_of_allowance():
    data = example("checked-baggage")
    data["overall_decision"]["status"] = "prohibited"
    data["baggage_results"][0]["status"] = "prohibited"
    data["baggage_results"][0]["item_safety"]["status"] = "prohibited"
    data["item_results"][0]["status"] = "prohibited"
    out = AgentOutput.model_validate(data)
    assert out.baggage_results[0].allowance.status == "allowed"
    assert out.overall_decision.status == "prohibited"


def test_no_fifth_intent_for_initial_question():
    data = example("cabin-item")
    data["normalized_input"]["intent"] = None
    for field in (data["missing_information"][0], data["next_question"]):
        field.pop("item_id")
        field["attribute_name"] = "baggage_type"
    data["next_question"]["question"] = "Bạn định xách tay hay ký gửi?"
    assert AgentOutput.model_validate(data).next_question.item_id is None


def test_manual_review_may_include_preliminary_and_disagreeing_sources():
    data = example("checked-item")
    source = data["evidence"][0]
    source["verification_status"] = "preliminary"
    data.update(
        synthetic=False,
        processing_status="needs_review",
        item_results=[],
        overall_decision={"status": "manual_review", "reason": "Nguồn mâu thuẫn."},
        evidence=[source, source | {"evidence_id": "e2", "chunk_id": "c2"}],
        conflicts=[{"item_id": "f1", "reason": "Khác điều kiện.", "evidence_ids": ["e1", "e2"]}],
    )
    assert AgentOutput.model_validate(data).conflicts[0].evidence_ids == ("e1", "e2")
    data["conflicts"][0]["evidence_ids"] = ["e1", "e1"]
    with pytest.raises(ValidationError, match="duplicate evidence_id"):
        AgentOutput.model_validate(data)


@pytest.mark.parametrize(
    "field,invalid",
    [
        ("verification_status", "preliminary"),
        ("verification_status", "unverified"),
        ("effective_status", "expired"),
        ("effective_status", "suspended"),
        ("effective_status", "partially_repealed"),
        ("authority_tier", 5),
        ("baggage_scope", "cabin"),
        ("baggage_scope", "not_applicable"),
    ],
)
def test_source_cannot_support_this_decision(field, invalid):
    data = example("checked-item")
    data["synthetic"] = False
    source = data["evidence"][0]
    source["verification_status"] = "verified"
    assert AgentOutput.model_validate(data)
    source[field] = invalid
    with pytest.raises(ValidationError, match="decision evidence"):
        AgentOutput.model_validate(data)


@pytest.mark.parametrize("target", ["item_results", "baggage_results", "evidence"])
def test_no_duplicate_results_or_evidence(target):
    data = example("checked-baggage")
    data[target] *= 2
    with pytest.raises(ValidationError, match="duplicate"):
        AgentOutput.model_validate(data)


@pytest.mark.parametrize("target", ["item_results", "baggage_results"])
def test_completed_covers_known_subjects(target):
    data = example("checked-baggage")
    data[target] = []
    with pytest.raises(ValidationError, match="requires all"):
        AgentOutput.model_validate(data)


@pytest.mark.parametrize("target", ["item_safety", "weight", "dimensions", "allowance"])
def test_allowed_bag_needs_safety_and_all_allowance_checks(target):
    data = example("checked-baggage")
    del data["baggage_results"][0][target]
    with pytest.raises(ValidationError, match="allowed baggage"):
        AgentOutput.model_validate(data)


@pytest.mark.parametrize(
    "path,value,expected",
    [
        (("synthetic",), False, "synthetic evidence"),
        (("overall_decision", "evidence_ids"), ["ghost"], "unknown evidence_id"),
        (("item_results", 0, "item_id"), "ghost", "unknown item_id"),
        (("baggage_results", 0, "baggage_id"), "ghost", "unknown baggage_id"),
        (("baggage_results", 0, "weight", "evidence_ids"), ["ghost"], "unknown evidence_id"),
        (("item_results", 0, "status"), "prohibited", "contradicts"),
        (("overall_decision", "violations"), [{"reason": "x", "code": "bad"}], "violations"),
        (("overall_decision", "status"), "conditional", "conditions"),
        (("overall_decision", "status"), "manual_review", "unresolved"),
        (("normalized_input", "unresolved_mentions"), ["vật lạ"], "mentions"),
        (("processing_status",), "needs_review", "manual_review"),
        (("conflicts",), [{"reason": "x", "evidence_ids": ["e1", "e1"]}], "duplicate"),
    ],
)
def test_invalid_output_links_and_progress(path, value, expected):
    data = example("checked-baggage")
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValidationError, match=expected):
        AgentOutput.model_validate(data)


@pytest.mark.parametrize(
    "change,expected",
    [
        ({"next_question": None}, "next_question"),
        ({"missing_information": []}, "missing attribute"),
        ({"processing_status": "completed"}, "next_question"),
    ],
)
def test_pending_information_requires_one_linked_question(change, expected):
    with pytest.raises(ValidationError, match=expected):
        AgentOutput.model_validate(example("cabin-item") | change)


def test_question_cannot_point_at_another_item():
    data = example("cabin-baggage")
    data["next_question"]["item_id"] = "keo-1"
    with pytest.raises(ValidationError, match="same target"):
        AgentOutput.model_validate(data)


def test_real_conflicts_cannot_be_ignored():
    data = example("checked-item")
    data["evidence"].append(data["evidence"][0] | {"chunk_id": "second", "evidence_id": "e2"})
    data["conflicts"] = [{"reason": "Mâu thuẫn", "evidence_ids": ["e1", "e2"]}]
    with pytest.raises(ValidationError, match="requires review"):
        AgentOutput.model_validate(data)


def test_cannot_claim_success_while_asking_a_decisive_question():
    data = example("cabin-baggage")
    data["overall_decision"] = {"status": "allowed", "reason": "Test", "evidence_ids": ["e1"]}
    with pytest.raises(ValidationError, match="pending information"):
        AgentOutput.model_validate(data)
    data = example("cabin-baggage")
    data["normalized_input"]["intent"] = None
    with pytest.raises(ValidationError, match="resolved intent"):
        AgentOutput.model_validate(data)


@pytest.mark.parametrize("whole", [True, False])
def test_completed_requires_a_subject(whole):
    data = example("checked-baggage")
    data["normalized_input"].update(
        items=[], baggage=None, intent="check_checked_baggage" if whole else "check_checked_item"
    )
    data.update(item_results=[], baggage_results=[])
    with pytest.raises(ValidationError, match="check requires"):
        AgentOutput.model_validate(data)


@pytest.mark.parametrize("incomplete", ["pieces", "contents", "unassigned"])
def test_allowed_requires_known_inventory(incomplete):
    data = example("checked-baggage")
    bags = data["normalized_input"]["baggage"]
    if incomplete == "pieces":
        bags["pieces_complete"] = False
    elif incomplete == "contents":
        del bags["pieces"][0]["contents_complete"]
    else:
        bags["pieces"][0]["item_ids"] = []
    with pytest.raises(ValidationError, match=r"inventory|unassigned"):
        AgentOutput.model_validate(data)


def test_findings_must_be_supported_by_the_same_decision():
    data = example("checked-item")
    data["item_results"][0]["conditions"][0]["evidence_ids"] = ["unrelated"]
    with pytest.raises(ValidationError, match="supporting evidence_id"):
        AgentOutput.model_validate(data)
    data = example("cabin-baggage")
    data["item_results"][1]["violations"][0]["item_id"] = "pin-1"
    with pytest.raises(ValidationError, match="another item"):
        AgentOutput.model_validate(data)


def test_source_dates_checked_against_applicable_legs_including_boundary():
    data = example("checked-item")
    data["normalized_input"]["trip"] = {
        "segments": [
            {"segment_id": "a", "departure_date": "2026-04-01"},
            {"segment_id": "b", "departure_date": "2026-04-02"},
        ]
    }
    source = data["evidence"][0]
    source.update(effective_from="2026-04-01", effective_to="2026-04-02")
    assert AgentOutput.model_validate(data)
    source["effective_from"] = "2026-04-02"
    with pytest.raises(ValidationError, match="flight date"):
        AgentOutput.model_validate(data)
    source["segment_id"] = "b"
    assert AgentOutput.model_validate(data)
    source["segment_id"] = "c"
    with pytest.raises(ValidationError, match="segment_id"):
        AgentOutput.model_validate(data)
