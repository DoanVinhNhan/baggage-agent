import pytest
from pydantic import ValidationError

from flight_baggage_agent.domain.models.attribute import (
    Charge,
    Flag,
    Length,
    LiquidAmount,
    Volume,
)
from flight_baggage_agent.domain.models.category import ItemClassification
from flight_baggage_agent.domain.models.item import (
    BatteryProperties,
    Item,
    LiquidProperties,
    PackagingProperties,
    SharpProperties,
)


def test_charge_does_not_imply_energy_or_voltage():
    battery = BatteryProperties(capacity_mah=Charge(state="provided", value=20000))
    item = Item(item_id="p", raw_name="sạc dự phòng", battery=battery)
    assert item.battery.capacity_wh.state == "unknown"
    assert item.battery.voltage_v.value is None
    assert item.battery.battery_chemistry.value is None
    assert item.liquid is None and item.quantity.value is None


def test_distinct_instances_of_same_category():
    perfume = ItemClassification(
        category_id="perfume_cosmetics",
        subtype_id="perfume",
        confidence=0.9,
        method="alias",
        source="ontology-v0",
    )
    bottles = tuple(
        Item(
            item_id=str(n),
            raw_name="Nước hoa",
            classifications=(perfume,),
            liquid=LiquidProperties(container_volume_ml=Volume(state="provided", value=n)),
        )
        for n in (75, 120)
    )
    assert bottles[0].item_id != bottles[1].item_id
    assert [x.liquid.container_volume_ml.value for x in bottles] == [75, 120]
    assert all(x.liquid.actual_volume_ml.value is None for x in bottles)


def test_multiple_categories_and_unknown_item():
    classes = tuple(
        ItemClassification(category_id=c, confidence=0.8, method="alias", source="v0")
        for c in ("liquids_gels_creams", "food_biological")
    )
    item = Item(
        item_id="f",
        raw_name="nước mắm",
        classifications=classes,
        packaging=PackagingProperties(sealed=Flag(state="provided", value=True)),
    )
    assert len(item.classifications) == 2
    assert item.packaging.leakproof.value is None
    unknown = Item(item_id="x", raw_name="Vật lạ")
    assert unknown.classifications == () and unknown.normalized_name is None
    with pytest.raises(ValidationError, match="duplicate category_id"):
        Item(item_id="f", raw_name="nước mắm", classifications=classes * 2)


@pytest.mark.parametrize("field", ["item_id", "raw_name"])
def test_nonempty_item_identity(field):
    data = dict(item_id="x", raw_name="item")
    data[field] = "  "
    with pytest.raises(ValidationError):
        Item(**data)


def test_container_capacity_is_per_bottle():
    liquid = LiquidProperties(
        container_volume_ml=Volume(state="provided", value=120),
        actual_volume_ml=LiquidAmount(state="provided", value=60),
        total_volume_ml=LiquidAmount(state="provided", value=180),
    )
    assert liquid.container_volume_ml.value == 120
    with pytest.raises(ValidationError, match="capacity"):
        LiquidProperties(
            container_volume_ml=Volume(state="provided", value=120),
            actual_volume_ml=LiquidAmount(state="provided", value=121),
        )


def test_blade_cannot_exceed_overall_length():
    with pytest.raises(ValidationError, match="blade"):
        SharpProperties(
            blade_length_cm=Length(state="provided", value=10),
            total_length_cm=Length(state="provided", value=8),
        )


def test_declared_total_must_fit_known_containers():
    total = LiquidAmount(state="provided", value=800)
    with pytest.raises(ValidationError, match="less than"):
        LiquidProperties(
            actual_volume_ml=total, total_volume_ml=LiquidAmount(state="provided", value=1)
        )
    liquid = LiquidProperties(
        container_volume_ml=Volume(state="provided", value=100), total_volume_ml=total
    )
    with pytest.raises(ValidationError, match="all containers"):
        Item(
            item_id="a",
            raw_name="mỹ phẩm",
            liquid=liquid,
            quantity={"state": "provided", "value": 7},
        )
    assert Item(
        item_id="b", raw_name="mỹ phẩm", liquid=liquid, quantity={"state": "provided", "value": 8}
    )
