"""Regression cases for single-turn normalization, without an index or API key."""

import json
import unicodedata
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from flight_baggage_agent.domain.models.input import AgentInput, NormalizedInput
from flight_baggage_agent.domain.models.intent import Intent, ItemLocation
from flight_baggage_agent.domain.models.item import AlcoholByVolume
from flight_baggage_agent.domain.models.passenger import PassengerContext
from flight_baggage_agent.domain.models.trip import Trip
from flight_baggage_agent.domain.services import InputNormalizer
from flight_baggage_agent.knowledge.ontology import (
    OntologyCategory,
    OntologyMatcher,
    OntologySpec,
)

ROOT = Path(__file__).resolve().parents[3]
DATA = json.loads(
    (ROOT / "data/eval/domain/input-normalization-v1.json").read_text(encoding="utf-8")
)
CASES = DATA["cases"]


@pytest.fixture(scope="module")
def normalizer():
    return InputNormalizer(
        OntologyMatcher.from_json(ROOT / "data/processed/ontology/ontology_v0.json")
    )


@pytest.fixture
def normalize(normalizer):
    def run(text, **context):
        return normalizer.normalize(
            AgentInput(conversation_id="a", raw_text=text, **context)
        )

    return run


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_free_text_regression(normalize, normalizer, case):
    result = normalize(case["text"])
    assert result.intent == case["intent"]
    assert [x.normalized_name for x in result.items] == case["names"]
    gaps = normalizer.missing_information(result)
    assert len(gaps) == len({gap.key for gap in gaps})
    for gap in gaps:
        gap.check_target(result.item_ids, result.baggage_ids, result.segment_ids)
    for item in result.items:
        expected_classes = (
            DATA["classifications"][item.normalized_name]
            if item.normalized_name
            else []
        )
        assert [
            [c.category_id, c.subtype_id] for c in item.classifications
        ] == expected_classes
        if result.intent:
            assert item.location.value == result.intent.baggage_type.value
    assert any(m.attribute_name == "intent" for m in gaps) == (case["intent"] is None)
    for path, expected in case["expect"].items():
        actual = result
        for key in path.split("."):
            actual = actual[int(key)] if key.isdecimal() else getattr(actual, key)
        if isinstance(expected, list):
            expected = tuple(expected)
        assert actual == expected, path
    assert result.original_input.raw_text == case["text"]
    assert NormalizedInput.model_validate_json(result.model_dump_json()) == result
    assert result == normalize(case["text"])


def test_distinct_items_and_quantities(normalize):
    a, b = normalize("Nước hoa 75 ml và 2 chai nước hoa 120 ml xách tay").items
    assert a.item_id != b.item_id
    assert a.quantity.value is None and b.quantity.value == 2
    assert a.liquid.container_volume_ml.value == 75
    assert b.liquid.container_volume_ml.value == 120


def test_units_are_local_and_lossless(normalize):
    raw = "  Sạc dự phòng 20.000mAh 3,7V, nước hoa 0,075 l và kéo lưỡi 80 mm xách tay  "
    result = normalize(raw)
    assert result.original_input.raw_text == raw
    a, b, c = result.items
    assert a.raw_name == "Sạc dự phòng"
    assert a.battery.capacity_mah.value == 20000
    assert a.battery.capacity_mah.raw_value == "20.000mAh"
    assert a.battery.voltage_v.value == Decimal("3.7")
    assert a.battery.capacity_wh.value is None
    assert b.liquid.container_volume_ml.value == 75
    assert b.liquid.container_volume_ml.raw_value == "0,075 l"
    assert c.sharp.blade_length_cm.value == 8
    assert a.liquid is b.battery is c.liquid is c.battery is None


def test_nfc_and_unaccented(normalize):
    raw = unicodedata.normalize("NFD", "Ky gui 1,5 lít nước mắm đã đóng kín")
    result = normalize(raw)
    assert result.original_input.raw_text == raw
    (item,) = result.items
    assert item.liquid.total_volume_ml.value == 1500
    assert item.liquid.container_volume_ml.value is None
    assert item.packaging.sealed.value is True
    assert item.packaging.leakproof.value is None
    assert {c.category_id for c in item.classifications} == {
        "liquids_gels_creams",
        "food_biological",
    }
    assert (
        normalize("sac du phong 10Ah xach tay").items[0].battery.capacity_mah.value
        == 10000
    )


def test_bare_blade_size_is_ambiguous(normalize):
    result = normalize("Kéo 8 cm trong hành lý ký gửi")
    assert result.items[0].sharp.blade_length_cm.value is None
    assert "8 cm" in result.unresolved_mentions


def test_conflicting_observations(normalize):
    r = normalize("Sạc dự phòng 90 Wh hoặc 110 Wh xách tay")
    assert r.items[0].battery.capacity_wh.value is None
    assert r.unresolved_mentions == ("90 Wh", "110 Wh")


def test_actual_content_and_capacity(normalize):
    (bottle,) = normalize("Chai dầu gội 120ml còn 60ml xách tay").items
    assert bottle.liquid.container_volume_ml.value == 120
    assert bottle.liquid.actual_volume_ml.value == 60


def test_ambiguous_or_conflicting_scope(normalize):
    assert normalize("Vali mang lên máy bay?").intent is None
    assert normalize("Pin dự phòng ký gửi hay xách tay?").intent is None
    assert normalize("máy tính xách tay ký gửi").intent == Intent.CHECK_CHECKED_ITEM
    assert (
        normalize("Nước hoa", intent_hint=Intent.CHECK_CABIN_ITEM).intent
        == Intent.CHECK_CABIN_ITEM
    )
    assert normalize("Kéo ký gửi", intent_hint=Intent.CHECK_CABIN_ITEM).intent is None


def test_typos_need_confirmation(normalize):
    result = normalize("sac du phog 10.000 mAh xach tay")
    (item,) = result.items
    assert item.normalized_name == "pin dự phòng"
    assert item.classifications[0].needs_confirmation
    assert item.raw_name in result.unresolved_mentions


def test_unknown_mentions_are_not_lost(normalize):
    (item,) = normalize("Có được mang ABC-123 trong hành lý ký gửi không?").items
    assert item.raw_name == "ABC-123"
    assert not item.classifications
    assert item.normalized_name is None
    r = normalize("Tôi xách tay máy Z-88 và nước hoa 50 ml")
    assert r.items[0].raw_name == "máy Z-88"
    assert r.items[0].liquid is None
    assert r.items[1].liquid.container_volume_ml.value == 50
    assert "máy Z-88" in r.unresolved_mentions


def test_context_is_preserved(normalize):
    trip = Trip(mentioned_carrier="VJ")
    passenger = PassengerContext(passenger_type="child")
    result = normalize("Nước hoa xách tay", trip=trip, passenger=passenger)
    assert result.trip == trip
    assert result.passenger == passenger


def test_invalid_abv(normalize):
    with pytest.raises(ValidationError):
        AlcoholByVolume(state="provided", value=101)
    r = normalize("chai rượu 101% ký gửi")
    assert r.items[0].alcohol.abv_percent.value is None
    assert "101%" in r.unresolved_mentions


@pytest.mark.parametrize("raw", ["-15Wh", "0Wh", "-5V", "0mAh"])
def test_invalid_battery_measurements(normalize, raw):
    r = normalize(f"Pin dự phòng {raw} xách tay")
    battery = r.items[0].battery
    assert (
        battery.capacity_wh.value
        is battery.voltage_v.value
        is battery.capacity_mah.value
        is None
    )
    assert raw in r.unresolved_mentions


def test_total_capacity_conflicts_do_not_discard_other_items(normalize):
    result = normalize("Ký gửi 2 chai nước hoa 100ml tổng 250ml, rượu 15%")
    bottle, wine = result.items
    assert bottle.quantity.value == 2
    assert (
        bottle.liquid.total_volume_ml.value
        is bottle.liquid.container_volume_ml.value
        is None
    )
    assert result.unresolved_mentions == ("100ml", "250ml")
    assert wine.alcohol.abv_percent.value == 15
    assert normalize("Dầu gội 100ml còn 60ml tổng 50ml ký gửi").unresolved_mentions == (
        "60ml",
        "50ml",
    )
    assert normalize("Kéo lưỡi 8 cm cả cây 6 cm xách tay").unresolved_mentions == (
        "8 cm",
        "6 cm",
    )


def test_zero_actual_and_decimal_dot(normalize):
    (bottle,) = normalize("Chai nước hoa 0.075l còn 0ml ký gửi").items
    assert bottle.liquid.container_volume_ml.value == 75
    assert bottle.liquid.actual_volume_ml.value == 0


def test_mixed_scopes_do_not_default_to_intent_hint(normalize):
    r = normalize(
        "Xách tay pin dự phòng, ký gửi nước hoa 100ml",
        intent_hint=Intent.CHECK_CABIN_ITEM,
    )
    assert r.intent is None
    assert [i.location for i in r.items] == [ItemLocation.CABIN, ItemLocation.CHECKED]
    assert r.original_input.raw_text in r.unresolved_mentions
    assert normalize("Pin dự phòng ký gửi hay xách tay?").items[0].location is None


def test_unaccented_description_is_not_a_medicine_or_crutch(normalize):
    r = normalize("Vali ky gui nang 20kg kich thuoc 550x400x230 mm")
    assert not r.items and not r.unresolved_mentions
    (bag,) = r.baggage.pieces
    assert bag.weight_kg.value == 20
    assert bag.dimensions.height_cm.value == 23


def test_piece_and_contents_weights_are_distinct(normalize):
    r = normalize("Vali cabin 7 kg có laptop 2 kg và sạc dự phòng 200g")
    assert [i.weight_kg.value for i in r.items] == [2, Decimal("0.2")]
    assert r.baggage.pieces[0].weight_kg.value == 7
    assert r.baggage.pieces[0].item_ids == ("item-1", "item-2")
    assert normalize("Đá khô 500g trong hành lý ký gửi").items[
        0
    ].weight_kg.value == Decimal("0.5")
    assert not normalize("Xách tay nước hoa và laptop 2kg").baggage.pieces


def test_conflicting_piece_weights(normalize):
    r = normalize("Vali ký gửi 20 kg hoặc 22 kg")
    assert r.baggage.pieces[0].weight_kg.value is None
    assert r.unresolved_mentions == ("20 kg", "22 kg")
    assert normalize("Vali ký gửi -3kg").unresolved_mentions == ("-3kg",)


def test_flag_questions_are_not_facts(normalize):
    assert (
        normalize("Laptop có cần tắt nguồn khi ký gửi không?")
        .items[0]
        .powered_off.value
        is None
    )
    assert normalize("Laptop chưa tắt nguồn ký gửi").items[0].powered_off.value is False
    assert normalize("Kéo cần bọc kín để ký gửi?").items[0].packaging is None


def test_flight_is_not_an_unknown_object(normalize):
    r = normalize("VN123 ngày 03/05/2027, vali cabin 7kg")
    assert not r.items and not r.unresolved_mentions
    (leg,) = r.trip.segments
    assert leg.flight_number == "VN123"
    assert leg.departure_date == date(2027, 5, 3)
    assert leg.operating_carrier is None


def test_missing_observations_have_specific_targets(normalize, normalizer):
    r = normalize("Vali xách tay có sạc dự phòng 20.000mAh và 2 cái đèn pin")
    missing = {
        (m.item_id, m.baggage_id, m.attribute_name)
        for m in normalizer.missing_information(r)
    }
    assert ("item-1", None, "battery.capacity_wh") in missing
    assert ("item-1", None, "battery.voltage_v") in missing
    assert ("item-1", None, "battery.capacity_mah") not in missing
    assert ("item-2", None, "classifications") in missing
    assert (None, "bag-1", "weight_kg") in missing
    assert r.items[1].raw_name == "đèn pin" and r.items[1].quantity.value == 2


def test_catalog_is_injected_and_versioned():
    category = OntologyCategory(
        category_id="custom",
        display_name_vi="Đèn",
        display_name_en="Light",
        aliases_vi=["đèn du lịch"],
        decision_attributes=["weight_kg"],
    )
    spec = OntologySpec(
        ontology_version="custom-v1", source_basis="test", categories=[category]
    )
    service = InputNormalizer(OntologyMatcher(spec))
    r = service.normalize(
        AgentInput(conversation_id="x", raw_text="Xách tay đèn du lịch và nước hoa")
    )
    light, other = r.items
    assert light.classifications[0].category_id == "custom"
    assert light.classifications[0].source == "ontology-custom-v1"
    assert not other.classifications
    assert service.missing_information(r)[0].attribute_name == "weight_kg"


@pytest.mark.parametrize("raw", ["20 000", "20,000", "20.000", "20000"])
def test_milliamp_hours_grouping(normalize, raw):
    (item,) = normalize(f"Sạc dự phòng {raw} mAh xách tay").items
    assert item.battery.capacity_mah.value == 20000
    assert item.battery.capacity_mah.raw_value == f"{raw} mAh"
    assert item.battery.battery_condition.value is None


def test_accessory_clause_stays_with_the_device(normalize):
    r = normalize("Laptop đã tắt nguồn, pin không tháo rời, có được ký gửi không?")
    assert r.intent == Intent.CHECK_CHECKED_ITEM
    (device,) = r.items
    assert device.battery.battery_removable.value is False
    assert device.powered_off.value is True
    assert (
        normalize("Pin dự phòng bị phồng xách tay")
        .items[0]
        .battery.battery_condition.value
        == "bị phồng"
    )


def test_two_bags_do_not_create_fake_items(normalize):
    r = normalize("Balo cabin 5kg và va li xách tay 7kg")
    assert not r.items and not r.unresolved_mentions
    assert [p.weight_kg.value for p in r.baggage.pieces] == [5, 7]


def test_known_and_unclassified_items_share_one_list(normalize):
    r = normalize("Vali xách tay gồm thuốc nhỏ mắt 15 ml, một bộ ABC và 1 máy ảnh")
    drops, unknown, camera = r.items
    assert drops.liquid.container_volume_ml.value == 15
    assert unknown.normalized_name is None
    assert unknown.raw_name in r.unresolved_mentions
    assert camera.classifications[0].subtype_id == "camera"
    assert r.baggage.pieces[0].item_ids == ("item-1", "item-2", "item-3")
