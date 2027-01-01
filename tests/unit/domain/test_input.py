import pytest
from pydantic import ValidationError

from flight_baggage_agent.domain.models.input import AgentInput, NormalizedInput
from flight_baggage_agent.domain.models.intent import Intent
from flight_baggage_agent.domain.models.item import Item


def test_preserve_raw_text_and_ambiguity():
    raw = AgentInput(conversation_id="a", raw_text="  Vali mang lên máy bay?  ")
    n = NormalizedInput(original_input=raw, unresolved_mentions=("vali",))
    assert raw.locale == "vi-VN" and raw.raw_text == "  Vali mang lên máy bay?  "
    assert n.intent is None and n.items == () and n.unresolved_mentions == ("vali",)
    assert n.trip is None and n.passenger is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("conversation_id", " "),
        ("raw_text", "\n "),
        ("received_at", "2026-01-01T10:00:00"),
        ("intent_hint", "check_bag"),
    ],
)
def test_missing_or_invalid_turn(field, value):
    data = dict(conversation_id="x", raw_text="x")
    data[field] = value
    with pytest.raises(ValidationError):
        AgentInput(**data)


@pytest.mark.parametrize("intent", list(Intent))
def test_all_intents_accept_partial_input(intent):
    raw = AgentInput(conversation_id="x", raw_text="Nước mắm", intent_hint=intent)
    normalized = NormalizedInput(original_input=raw, intent=intent)
    assert normalized.intent == intent
    assert NormalizedInput.model_validate_json(normalized.model_dump_json()) == normalized


def test_duplicate_item_id():
    item = Item(item_id="x", raw_name="Nước hoa")
    with pytest.raises(ValidationError, match="duplicate item_id"):
        NormalizedInput(
            original_input={"conversation_id": "a", "raw_text": "x"}, items=(item, item)
        )


def test_location_may_be_unknown_when_intent_is_not_resolved():
    data = dict(
        original_input={"conversation_id": "x", "raw_text": "pin"},
        items=[{"item_id": "p", "raw_name": "pin", "location": "cabin"}],
        baggage={"pieces": [{"baggage_id": "b", "item_ids": ["p"]}]},
    )
    assert NormalizedInput(**data).intent is None
    assert NormalizedInput(intent="check_cabin_baggage", **data).items[0].location == "cabin"
    data["baggage"]["pieces"][0]["personal_item"] = True
    with pytest.raises(ValidationError, match="personal item"):
        NormalizedInput(intent="check_checked_baggage", **data)


@pytest.mark.parametrize(
    "item_id,location,kind,reason",
    [
        ("missing", "cabin", "cabin", "unknown item_id"),
        ("i", "checked", "cabin", "location"),
        ("i", "on_person", "cabin", "on-person"),
        ("i", "checked", "checked", "intent"),
    ],
)
def test_invalid_packing(item_id, location, kind, reason):
    with pytest.raises(ValidationError, match=reason):
        NormalizedInput(
            original_input=AgentInput(conversation_id="x", raw_text="vali cabin"),
            intent="check_cabin_baggage",
            items=(Item(item_id="i", raw_name="pin", location=location),),
            baggage={"pieces": [{"baggage_id": "b", "baggage_type": kind, "item_ids": [item_id]}]},
        )
