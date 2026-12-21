"""Attach only explicit, local observations to one item at a time."""

import re
from collections import defaultdict

from ..models.attribute import Flag
from ..models.intent import ItemLocation
from ..models.item import (
    AlcoholProperties,
    BatteryProperties,
    Item,
    LiquidProperties,
    PackagingProperties,
    SharpProperties,
)
from .item_extractor import (
    AEROSOL,
    ALCOHOL,
    DEVICE,
    LIQUID,
    PERFUME,
    POWER,
    SHARP,
    Mention,
)
from .measurement_parser import Measure, measures, quantity, weight_scope
from .text import fold


def observation(m: Measure) -> dict:
    return {"value": m.value, "state": "provided", "source": "user", "raw_value": m.raw}


def flag(text: str, pattern: str) -> Flag:
    value = fold(text)
    match = re.search(rf"\b(?:(?:khong|chua)(?: duoc| co)?\s+)?(?:{pattern})\b", value)
    if not match:
        return Flag()
    if re.search(
        r"\b(?:can|phai|nen|cach|lam sao de)(?: duoc)?\s*$", value[: match.start()]
    ):
        return Flag()
    return Flag(
        state="provided",
        source="user",
        raw_value=text[match.start() : match.end()],
        value=not match[0].startswith(("khong ", "chua ")),
    )


def _packaging(text: str, sharp: bool) -> PackagingProperties | None:
    signals = {
        "sealed": "dong kin|niem phong|day kin",
        "leakproof": "chong ro ri",
        "protected_from_damage": "chong va dap|chong hu hong",
        "accidental_activation_prevented": "chong kich hoat",
    }
    if sharp:
        signals["sheathed"] = "boc kin|boc luoi|boc lai|boc|co bao luoi"
    flags = {name: flag(text, regex) for name, regex in signals.items()}
    return (
        PackagingProperties(**flags)
        if any(v.value is not None for v in flags.values())
        else None
    )


def bind_item(
    mention: Mention,
    item_id: str,
    text: str,
    left: int,
    right: int,
    location: ItemLocation | None,
    unresolved: list[str],
) -> Item:
    local = text[left:right]
    prefix = text[left : mention.start]
    folded = fold(local)
    categories = {c.category_id for c in mention.classifications}
    count = quantity(prefix)
    fields: dict[str, list[Measure]] = defaultdict(list)
    battery_kind = bool(categories & {POWER, DEVICE}) or bool(
        re.search(r"\b(?:pin|battery)\b", folded)
    )
    observations = measures(local)
    liquid_kind = bool(categories & {LIQUID, PERFUME, AEROSOL, ALCOHOL}) or (
        "medicines_medical_supplies" in categories
        and any(m.unit == "ml" for m in observations)
    )
    for measure in observations:
        before = folded[: measure.start]
        actual = measure.unit == "ml" and re.search(
            r"\b(?:con(?: lai)?|thuc te)\s*$", before
        )
        if measure.value < 0 or (
            measure.value == 0 and not actual and measure.unit != "%"
        ):
            unresolved.append(measure.raw)
            continue
        if measure.unit in ("Wh", "V", "mAh") and battery_kind:
            fields[measure.unit].append(measure)
        elif measure.unit == "ml" and liquid_kind:
            if actual:
                fields["actual"].append(measure)
            elif (
                re.search(r"\btong(?: cong| dung tich)?\s*$", before)
                or measure.end <= len(prefix)
                or (
                    mention.name == "nước mắm"
                    and not re.search(r"\b(?:chai|lo|binh|can)\b", folded)
                )
            ):
                fields["total"].append(measure)
            else:
                fields["container"].append(measure)
        elif measure.unit == "cm" and SHARP in categories:
            if re.search(r"\bluoi(?: dai)?\s*$", before):
                fields["blade"].append(measure)
            elif re.search(r"\b(?:tong chieu dai|toan bo|ca cay)\s*$", before):
                fields["length"].append(measure)
            else:
                unresolved.append(measure.raw)
        elif measure.unit == "%" and ALCOHOL in categories:
            if measure.value <= 100:
                fields["abv"].append(measure)
            else:
                unresolved.append(measure.raw)
        elif measure.unit == "kg" and weight_scope(before) == "item":
            fields["weight"].append(measure)

    # Conflicting values stay available for clarification. Never keep just the last one.
    values = {}
    for name, group in fields.items():
        if len({m.value for m in group}) == 1:
            values[name] = observation(group[0])
        else:
            unresolved.extend(m.raw for m in group)

    for part, whole in (
        ("actual", "container"),
        ("actual", "total"),
        ("blade", "length"),
    ):
        if (
            part in values
            and whole in values
            and values[part]["value"] > values[whole]["value"]
        ):
            unresolved.extend(values.pop(k)["raw_value"] for k in (part, whole))
    if (
        count.value is not None
        and "container" in values
        and "total" in values
        and values["total"]["value"] > count.value * values["container"]["value"]
    ):
        unresolved.extend(values.pop(k)["raw_value"] for k in ("container", "total"))

    battery = None
    if battery_kind:
        data = {
            "capacity_wh": values.get("Wh", {}),
            "capacity_mah": values.get("mAh", {}),
            "voltage_v": values.get("V", {}),
            "battery_removable": flag(local, "(?:the )?thao roi(?: duoc)?"),
            "terminal_protection": flag(local, "boc dau cuc|cach dien dau cuc"),
        }
        chemistry = re.search(
            r"\b(?:lithium(?:[ -](?:ion|metal))?|li-ion|li-po)\b", folded
        )
        if chemistry:
            data["battery_chemistry"] = {
                "state": "provided",
                "source": "user",
                "value": chemistry[0],
                "raw_value": local[chemistry.start() : chemistry.end()],
            }
        condition = re.search(
            r"\b(?<!du )(?<!chong )(?:khong )?(?:bi )?(?:phong|ro ri|hu hong)\b", folded
        )
        if condition:
            raw_condition = local[condition.start() : condition.end()]
            data["battery_condition"] = {
                "state": "provided",
                "source": "user",
                "value": raw_condition,
                "raw_value": raw_condition,
            }
        battery = BatteryProperties(**data)

    return Item(
        item_id=item_id,
        raw_name=text[mention.start : mention.end],
        normalized_name=mention.name if categories else None,
        classifications=mention.classifications,
        quantity=count,
        location=location,
        weight_kg=values.get("weight", {}),
        battery=battery,
        packaging=_packaging(local, SHARP in categories),
        powered_off=flag(local, "tat hoan toan|tat nguon")
        if DEVICE in categories
        else Flag(),
        liquid=LiquidProperties(
            container_volume_ml=values.get("container", {}),
            actual_volume_ml=values.get("actual", {}),
            total_volume_ml=values.get("total", {}),
        )
        if liquid_kind
        else None,
        alcohol=AlcoholProperties(abv_percent=values.get("abv", {}))
        if ALCOHOL in categories
        else None,
        sharp=SharpProperties(
            blade_length_cm=values.get("blade", {}),
            total_length_cm=values.get("length", {}),
        )
        if SHARP in categories
        else None,
    )
