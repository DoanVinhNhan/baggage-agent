"""Search-term tests use domain objects only, no classifier, corpus or network."""

import pytest

from flight_baggage_agent.application.queries.retrieval_terms import item_terms
from flight_baggage_agent.domain.models.category import ItemClassification
from flight_baggage_agent.domain.models.item import BatteryProperties, Item


def classification(category: str, subtype: str | None = None, **kwargs) -> ItemClassification:
    return ItemClassification(
        category_id=category,
        subtype_id=subtype,
        method="fixture",
        source="unit-test",
        confidence=0.93,
        **kwargs,
    )


@pytest.mark.parametrize("name", ["nước mắm", "Nuoc mam", "chai nước mắm", "Fish sauce"])
def test_fish_sauce_also_searches_for_odour_and_leaks(name):
    item = Item(
        item_id="sauce",
        raw_name="chai",
        normalized_name=name,
        classifications=(classification("liquids_gels_creams", "condiment_liquid"),),
    )
    subject, topics = item_terms(item)
    assert "fish sauce" in subject
    assert {t.purpose for t in topics} == {"volume", "packaging", "odour"}
    assert any("fermented foods" in t.en for t in topics)
    assert any("chống rò rỉ" in t.vi for t in topics)


def test_other_condiment_does_not_become_fish_sauce():
    item = Item(
        item_id="oil",
        raw_name="dau an",
        normalized_name="dầu ăn",
        classifications=(classification("liquids_gels_creams", "condiment_liquid"),),
    )
    subject, topics = item_terms(item)
    assert "fish sauce" not in subject
    assert "odour" not in {t.purpose for t in topics}


def test_two_classifications_merge_related_topics_without_losing_vocabulary():
    item = Item(
        item_id="bottle",
        raw_name="chai",
        normalized_name="nước hoa",
        classifications=(
            classification("perfume_cosmetics", "perfume"),
            classification("liquids_gels_creams"),
        ),
    )
    _, topics = item_terms(item)
    assert [t.purpose for t in topics] == ["volume", "packaging"]
    assert "mỹ phẩm" in topics[0].vi and "vật chứa" in topics[0].vi


def test_smart_luggage_respects_explicit_negative_and_unknown():
    fields = dict(
        item_id="bag",
        raw_name="vali",
        normalized_name="vali thông minh",
        classifications=(classification("battery_powered_electronics", "smart_luggage"),),
    )
    item = Item(**fields, battery=BatteryProperties())
    assert "non-removable" not in item_terms(item)[0]
    assert "lithium" not in item_terms(item)[0]
    fixed = Item(
        **fields,
        battery=BatteryProperties(
            battery_removable={"state": "provided", "value": False},
            battery_chemistry={"state": "provided", "value": "lithium"},
        ),
    )
    subject, _ = item_terms(fixed)
    assert "non-removable" in subject and "lithium" in subject


def test_tentative_classification_and_raw_mention_do_not_leak_into_terms():
    item = Item(
        item_id="unknown",
        raw_name="mô tả chưa được xác nhận",
        classifications=(classification("sharp_objects", "scissors", needs_confirmation=True),),
    )
    assert item_terms(item) == ("", ())


def test_confirmed_category_alone_is_enough_to_focus_the_search():
    item = Item(
        item_id="unknown-brand",
        raw_name="tên thương mại chưa rõ",
        classifications=(classification("power_bank_spare_battery"),),
    )
    subject, topics = item_terms(item)
    assert "spare batteries" in subject and "thương mại" not in subject
    assert {topic.purpose for topic in topics} == {"capacity", "packaging"}
