from decimal import Decimal

import pytest
from pydantic import ValidationError

from flight_baggage_agent.domain.models.attribute import (
    Attribute,
    Charge,
    Energy,
    Flag,
    Length,
    LiquidAmount,
    Quantity,
    Voltage,
    Volume,
    Weight,
)
from flight_baggage_agent.domain.models.intent import BaggageType, Intent, ItemLocation


def test_four_intents_and_locations():
    assert {(i.baggage_type, i.whole_baggage) for i in Intent} == {
        (kind, whole) for kind in BaggageType for whole in (False, True)
    }
    assert Intent.CHECK_CABIN_ITEM.baggage_type == "cabin"
    assert Intent.CHECK_CHECKED_BAGGAGE.whole_baggage
    assert ItemLocation.ON_PERSON != ItemLocation.PERSONAL_ITEM


def test_raw_and_normalized_values_survive_round_trip():
    amount = Charge(value="20000", state="provided", raw_value=" 20.000 mAh ")
    assert amount.value == Decimal("20000")
    assert amount.raw_value == " 20.000 mAh "
    assert Charge.model_validate_json(amount.model_dump_json()) == amount
    with pytest.raises(ValidationError, match="frozen"):
        amount.value = 1


@pytest.mark.parametrize("state", ["unknown", "not_applicable"])
def test_missing_is_neither_false_nor_zero(state):
    assert Flag(state=state).value is None
    with pytest.raises(ValidationError):
        Flag(state=state, value=False)
    with pytest.raises(ValidationError):
        Quantity(state=state, confirmed=True)
    assert Flag(state="provided", value=False).value is False


@pytest.mark.parametrize("missing", ["value", "source", "method", "confidence"])
def test_inferred_data_needs_provenance(missing):
    data = dict(state="inferred", value="1.50", source="turn-1", method="conversion", confidence=0)
    assert Weight(**data).value == Decimal("1.50")
    del data[missing]
    with pytest.raises(ValidationError):
        Weight(**data)


@pytest.mark.parametrize(
    "data",
    [
        {"state": "provided"},
        {"confidence": -0.1},
        {"confidence": 1.5},
        {"confidence": float("nan")},
        {"extra": "unknown"},
        {"raw_value": "   "},
    ],
)
def test_invalid_attribute(data):
    with pytest.raises(ValidationError):
        Attribute[str](**data)


@pytest.mark.parametrize(
    "kind,unit",
    [
        (Charge, "mAh"),
        (Voltage, "V"),
        (Energy, "Wh"),
        (Length, "cm"),
        (Weight, "kg"),
        (Volume, "ml"),
    ],
)
def test_typed_measurements(kind, unit):
    assert kind().unit == unit
    assert kind(state="provided", value="0.125").value == Decimal("0.125")
    for value in (0, -1, "NaN", "Infinity", True):
        with pytest.raises(ValidationError):
            kind(state="provided", value=value)
    with pytest.raises(ValidationError):
        kind(state="provided", value=1, unit="wrong")


@pytest.mark.parametrize("value", [0, -1, True, 1.5, "1"])
def test_quantity_is_a_positive_integer(value):
    with pytest.raises(ValidationError):
        Quantity(state="provided", value=value)


def test_empty_liquid_content():
    assert LiquidAmount(state="provided", value=0).value == 0
    with pytest.raises(ValidationError):
        LiquidAmount(state="provided", value=-1)


@pytest.mark.parametrize("kind,value", [(Flag, True), (Quantity, 2)])
def test_unitless_attributes_cannot_be_mislabeled(kind, value):
    with pytest.raises(ValidationError):
        kind(state="provided", value=value, unit="Wh")
