"""Expose unknown observations without turning every field into a required question."""

from collections.abc import Mapping

from ..decisions.follow_up import MissingInformation
from ..models.attribute import AttributeState
from ..models.input import NormalizedInput
from .item_extractor import Category

# Only map fields that have a corresponding typed observation in this model.
_PATHS = {
    "quantity": "quantity",
    "weight_kg": "weight_kg",
    "battery_chemistry": "battery.battery_chemistry",
    "capacity_mah": "battery.capacity_mah",
    "capacity_wh": "battery.capacity_wh",
    "voltage_v": "battery.voltage_v",
    "battery_removable": "battery.battery_removable",
    "terminal_protection": "battery.terminal_protection",
    "battery_condition": "battery.battery_condition",
    "powered_off": "powered_off",
    "container_volume_ml": "liquid.container_volume_ml",
    "volume_ml": "liquid.container_volume_ml",
    "abv_percent": "alcohol.abv_percent",
    "blade_length_cm": "sharp.blade_length_cm",
    "sheathed": "packaging.sheathed",
}


def find_missing(
    result: NormalizedInput,
    categories: Mapping[str, Category],
) -> tuple[MissingInformation, ...]:
    gaps = []
    if result.intent is None:
        gaps.append(
            MissingInformation(
                attribute_name="intent",
                reason="Chưa rõ loại hành lý hoặc phạm vi cần kiểm tra.",
            )
        )
    elif not result.intent.whole_baggage and not result.items:
        gaps.append(
            MissingInformation(
                attribute_name="items", reason="Chưa xác định được vật cần kiểm tra."
            )
        )
    for item in result.items:
        if not item.classifications or any(
            c.needs_confirmation for c in item.classifications
        ):
            gaps.append(
                MissingInformation(
                    item_id=item.item_id,
                    attribute_name="classifications",
                    reason="Tên vật chưa khớp hoặc cần xác nhận nhóm vật phẩm.",
                )
            )
            continue
        paths = dict.fromkeys(
            _PATHS[name]
            for match in item.classifications
            if match.category_id in categories
            for name in categories[match.category_id].decision_attributes
            if name in _PATHS
        )
        for path in paths:
            observation = item
            for field in path.split("."):
                observation = getattr(observation, field, None)
            if observation is None or observation.state == AttributeState.UNKNOWN:
                gaps.append(
                    MissingInformation(
                        item_id=item.item_id,
                        attribute_name=path,
                        reason="Chưa có giá trị cho thuộc tính được danh mục đề cập.",
                    )
                )
    if result.intent and result.intent.whole_baggage:
        baggage = result.baggage
        if not baggage or not baggage.pieces:
            gaps.append(
                MissingInformation(
                    attribute_name="baggage.pieces",
                    reason="Chưa có thông tin từng kiện.",
                )
            )
        for piece in baggage.pieces if baggage else ():
            if piece.weight_kg.state == AttributeState.UNKNOWN:
                gaps.append(
                    MissingInformation(
                        baggage_id=piece.baggage_id,
                        attribute_name="weight_kg",
                        reason="Chưa rõ khối lượng của kiện này.",
                    )
                )
            if piece.dimensions is None:
                gaps.append(
                    MissingInformation(
                        baggage_id=piece.baggage_id,
                        attribute_name="dimensions",
                        reason="Chưa có số đo kích thước của kiện này.",
                    )
                )
    return tuple(gaps)
