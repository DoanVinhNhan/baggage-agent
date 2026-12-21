"""Normalized inputs cross the application boundary without any backend or LLM."""

from datetime import date
from pathlib import Path

import pytest

from flight_baggage_agent.application.orchestrators.retrieval_planner import (
    PlanningError,
    RetrievalPlanner,
)
from flight_baggage_agent.domain.models.input import AgentInput, NormalizedInput
from flight_baggage_agent.domain.models.intent import Intent
from flight_baggage_agent.domain.models.item import Item

ORIGINAL = AgentInput(conversation_id="private", raw_text="Đơn đặt chỗ ABC123 có được không?")
FIXTURE = Path(__file__).parents[2] / "fixtures/retrieval/fish_sauce.json"


def classified(name, category, subtype, **fields):
    return Item(
        item_id=name,
        normalized_name=name,
        raw_name="unprocessed phrase",
        classifications=[
            dict(
                category_id=category,
                subtype_id=subtype,
                confidence=1,
                source="fixture",
                method="manual",
            )
        ],
        **fields,
    )


def test_fish_sauce_five_focused_needs_and_no_decision():
    context = NormalizedInput.model_validate_json(FIXTURE.read_bytes())
    plan = RetrievalPlanner(top_k=3).plan(context)
    assert plan == RetrievalPlanner(top_k=3).plan(context)
    assert len(plan.needs) == 5
    queries = {n.purpose: n.queries[0] for n in plan.needs}
    assert set(queries) == {"carriage", "packaging", "volume", "odour", "airline_policy"}
    assert all(n.item_id == "sauce" and n.segment_id == "domestic" for n in plan.needs)
    assert all(q.top_k == 3 and q.carrier == "VJ" and q.country == "VN" for q in queries.values())
    assert all(
        q.baggage_type == "checked" and "fish sauce" in q.query_text for q in queries.values()
    )
    assert "thực phẩm dạng lỏng" in queries["carriage"].query_text
    assert "chống rò rỉ" in queries["packaging"].query_text
    assert "5000 ml" in queries["volume"].query_text
    assert "5000" not in queries["carriage"].query_text
    assert "fermented foods" in queries["odour"].query_text
    assert queries["airline_policy"].doc_categories == ("airline_policy",)
    assert all(context.original_input.raw_text not in q.query_text for q in queries.values())


@pytest.mark.parametrize("intent", list(Intent))
def test_three_items_have_independent_searches_for_every_intent(intent):
    items = (
        classified(
            "pin dự phòng",
            "power_bank_spare_battery",
            "power_bank",
            battery={"capacity_mah": {"state": "provided", "value": 20000}},
        ),
        classified(
            "kéo",
            "sharp_objects",
            "scissors",
            sharp={"blade_length_cm": {"state": "provided", "value": 6}},
        ),
        classified(
            "nước hoa",
            "perfume_cosmetics",
            "perfume",
            liquid={"container_volume_ml": {"state": "provided", "value": 125}},
        ),
    )
    context = NormalizedInput(original_input=ORIGINAL, intent=intent, items=items)
    plan = RetrievalPlanner().plan(context)
    assert {n.item_id for n in plan.needs if n.item_id} == context.item_ids
    assert ("allowance" in {n.purpose for n in plan.needs}) == intent.whole_baggage
    assert all(q.baggage_type == intent.baggage_type for n in plan.needs for q in n.queries)
    assert len({n.need_id for n in plan.needs}) == len(plan.needs)
    for item, value in zip(items, ("20000 mAh", "6 cm", "125 ml"), strict=True):
        texts = [q.query_text for n in plan.needs if n.item_id == item.item_id for q in n.queries]
        assert any(value in text for text in texts)
        for text in texts:
            assert item.normalized_name in text
            assert all(other.normalized_name not in text for other in items if other != item)
            assert "ABC123" not in text and "unprocessed phrase" not in text
            assert "100 Wh" not in text


def test_multi_leg_searches_separate_carriers_origins_and_destination():
    context = NormalizedInput(
        original_input=AgentInput(
            conversation_id="id",
            raw_text="câu hỏi",
            trip={
                "segments": [
                    dict(
                        segment_id="first",
                        origin={"country": "VN"},
                        destination={"country": "SG"},
                        operating_carrier="VJ",
                        marketing_carrier="VN",
                        departure_date="2026-11-01",
                    ),
                    dict(
                        segment_id="next",
                        origin={"country": "SG", "airport": "SIN"},
                        destination={"country": "JP"},
                        operating_carrier="VN",
                        departure_date="2026-11-02",
                    ),
                ]
            },
        ),
        items=[classified("thịt khô", "food_biological", "dry_food")],
        intent="check_checked_item",
    )
    needs = RetrievalPlanner().plan(context).needs
    carriage = [n.queries[0] for n in needs if n.purpose == "carriage"]
    assert [(q.country, q.carrier, q.flight_date) for q in carriage] == [
        ("VN", "VJ", date(2026, 11, 1)),
        ("SG", "VN", date(2026, 11, 2)),
    ]
    assert all("quốc tế" in q.query_text for q in carriage)
    local = [n for n in needs if n.purpose in ("transit", "import")]
    assert {(n.purpose, n.segment_id, n.queries[0].country) for n in local} == {
        ("transit", "next", "SG"),
        ("import", "next", "JP"),
    }
    assert all(n.queries[0].carrier is None for n in local)
    assert all("airline_policy" not in n.queries[0].doc_categories for n in local)
    assert "SIN" in next(n for n in local if n.purpose == "transit").queries[0].query_text


def test_carrier_mention_is_a_hint_and_marketing_carrier_is_not_operator():
    context = NormalizedInput(
        original_input=ORIGINAL,
        intent="check_cabin_item",
        items=[Item(item_id="a", raw_name="x", normalized_name="gốm")],
        trip={
            "mentioned_carrier": "Vietjet",
            "segments": [
                {"segment_id": "leg", "marketing_carrier": "VN", "destination": {"country": "VN"}}
            ],
        },
    )
    needs = RetrievalPlanner().plan(context).needs
    assert [n.purpose for n in needs] == ["carriage", "airline_policy", "import"]
    assert needs[2].queries[0].country == "VN"
    assert all(n.queries[0].carrier is None for n in needs)
    assert "airline_policy" not in needs[0].queries[0].doc_categories
    assert "Vietjet Air" in needs[1].queries[0].query_text


def test_piece_specific_and_infant_allowances_are_separate_from_item_issues():
    context = NormalizedInput(
        original_input=ORIGINAL,
        intent="check_cabin_baggage",
        trip={"segments": [{"segment_id": "leg", "operating_carrier": "VJ", "fare_family": "Eco"}]},
        passenger={"accompanied_infant": {"state": "provided", "value": True}},
        items=[classified("sữa", "liquids_gels_creams", None)],
        baggage={
            "pieces": [
                {"baggage_id": "bag", "item_ids": ["sữa"]},
                {"baggage_id": "purse", "personal_item": True},
            ]
        },
    )
    needs = RetrievalPlanner().plan(context).needs
    limits = {n.baggage_id: n.queries[0] for n in needs if n.purpose == "piece_limits"}
    assert set(limits) == {"bag", "purse"}
    assert "personal item" in limits["purse"].query_text
    assert "personal item" not in limits["bag"].query_text
    assert all("Eco" in q.query_text for q in limits.values())
    assert any(n.purpose == "exception" and n.item_id == "sữa" for n in needs)
    assert any(n.purpose == "infant" and n.item_id is None for n in needs)


def test_allowance_search_with_no_inventory_is_possible():
    context = NormalizedInput(original_input=ORIGINAL, intent="check_checked_baggage")
    needs = RetrievalPlanner().plan(context).needs
    assert {n.purpose for n in needs} == {"allowance", "piece_limits"}
    assert all(not n.item_id and not n.baggage_id for n in needs)


def test_transit_and_arrival_are_local_searches_even_if_sources_are_missing():
    context = NormalizedInput(
        original_input=ORIGINAL,
        intent="check_cabin_baggage",
        items=[classified("dầu gội", "liquids_gels_creams", "toiletry_liquid_gel")],
        trip={
            "segments": [
                {
                    "segment_id": "vn-sg",
                    "origin": {"country": "VN"},
                    "destination": {"country": "SG"},
                },
                {
                    "segment_id": "sg-jp",
                    "origin": {"country": "SG"},
                    "destination": {"country": "JP"},
                },
            ]
        },
    )
    needs = RetrievalPlanner().plan(context).needs
    transit = next(n for n in needs if n.purpose == "transit")
    assert "STEB" in transit.queries[0].query_text
    assert transit.queries[0].country == "SG"
    arrival = next(n for n in needs if n.purpose == "import")
    assert arrival.queries[0].country == "JP"
    assert arrival.item_id == context.items[0].item_id


def test_known_domestic_route_never_adds_import_even_without_origin():
    context = NormalizedInput(
        original_input=ORIGINAL,
        intent="check_cabin_item",
        items=[classified("sữa", "liquids_gels_creams", None)],
        trip={
            "route_type": "domestic",
            "segments": [{"segment_id": "first", "destination": {"country": "VN"}}],
        },
    )
    assert not {"import", "exception"} & {n.purpose for n in RetrievalPlanner().plan(context).needs}


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"intent": "check_cabin_item", "items": [{"item_id": "a", "raw_name": "?"}]},
        {
            "intent": "check_checked_item",
            "items": [
                {"item_id": "a", "raw_name": "x", "normalized_name": "đồ", "location": "cabin"}
            ],
        },
    ],
)
def test_missing_or_contradictory_scope_needs_clarification(fields):
    with pytest.raises(PlanningError):
        RetrievalPlanner().plan(NormalizedInput(original_input=ORIGINAL, **fields))
