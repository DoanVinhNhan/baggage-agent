"""Unit tests for Stage 3: Ontology v0 (12 categories) and Vietnamese alias normalizer."""

from __future__ import annotations

from pathlib import Path

from flight_baggage_agent.knowledge.ontology.matcher import OntologyMatcher
from flight_baggage_agent.knowledge.ontology.normalizer_vi import (
    extract_measurements,
    fold_vietnamese_accents,
    normalize_vietnamese_text,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
ONTOLOGY_PATH = REPO_ROOT / "data" / "processed" / "ontology" / "ontology_v0.json"


def test_ontology_v0_loads_all_12_categories() -> None:
    matcher = OntologyMatcher.from_json(ONTOLOGY_PATH)
    assert len(matcher.spec.categories) == 12
    expected_ids = {
        "power_bank_spare_battery",
        "battery_powered_electronics",
        "liquids_gels_creams",
        "perfume_cosmetics",
        "aerosols_pressurized",
        "alcoholic_beverages",
        "sharp_objects",
        "medicines_medical_supplies",
        "lighters_fuel",
        "food_biological",
        "sports_work_equipment",
        "mobility_personal_medical_devices",
    }
    assert {c.category_id for c in matcher.spec.categories} == expected_ids


def test_vietnamese_accent_folding_and_measurement_extraction() -> None:
    assert fold_vietnamese_accents("Đồ uống có cồn & pin dự phòng") == "Do uong co con & pin du phong"

    raw = "Tôi có cục sạc dự phòng 20.000 mAh, 1 chai nước hoa 100 ml và rượu 40 độ"
    norm = normalize_vietnamese_text(raw)
    assert norm.raw == raw  # Raw text must never be lost
    assert "sac du phong" in norm.folded

    meas = extract_measurements(raw)
    assert [(m.value, m.unit) for m in meas] == [
        (20000.0, "mAh"),
        (100.0, "ml"),
        (40.0, "%"),
    ]


def test_matcher_handles_diacritics_no_diacritics_and_multi_item_sentences() -> None:
    matcher = OntologyMatcher.from_json(ONTOLOGY_PATH)

    # Multi-item example directly from baggage-agent-plan.pdf Section 3.2
    multi = matcher.match_text("Tôi có pin dự phòng 20.000 mAh và chai nước hoa 100 ml, có xách tay được không?")
    assert [m.category_id for m in multi] == ["power_bank_spare_battery", "perfume_cosmetics"]
    assert multi[0].confidence >= 0.9
    assert "capacity_wh" in multi[0].decision_attributes

    # Accent-folded colloquial Vietnamese inputs
    cases = [
        ("sac du phong 10000mah", "power_bank_spare_battery"),
        ("chai nuoc mam 500ml", "liquids_gels_creams"),
        ("dao roc giay", "sharp_objects"),
        ("hop quet zippo", "lighters_fuel"),
        ("ruou vang 14 do", "alcoholic_beverages"),
        ("sau rieng dong hop", "food_biological"),
        ("xe lan dien", "mobility_personal_medical_devices"),
    ]
    for query, expected_cat in cases:
        found = matcher.match_text(query)
        assert found, f"Không nhận diện được '{query}'"
        assert found[0].category_id == expected_cat

    # Unknown item returns empty without fabricating a category
    assert matcher.match_text("đồ vật lạ xyz123") == []


def test_reliable_expansion_excludes_ambiguous_overlap_but_keeps_aliases():
    matcher = OntologyMatcher.from_json(ONTOLOGY_PATH)
    assert matcher.match_text("pin phòng")[0].match_type == "token_overlap"
    assert matcher.expand_query_terms("pin phòng")
    assert matcher.expand_query_terms("pin phòng", reliable_only=True) == []
    assert "pin dự phòng" in matcher.expand_query_terms("sạc dự phòng", reliable_only=True)
