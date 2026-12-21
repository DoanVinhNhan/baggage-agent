"""Bilingual search vocabulary. These terms describe what to look for, never a decision."""

from dataclasses import dataclass
from unicodedata import normalize

from flight_baggage_agent.domain.models.item import Item


@dataclass(frozen=True)
class Topic:
    purpose: str
    vi: str
    en: str


# Keys are ontology_v0 category IDs. Terms here narrow the search to a policy issue.
TOPICS = {
    "power_bank_spare_battery": (
        Topic(
            "capacity", "giới hạn năng lượng Wh số lượng chấp thuận", "Wh limits airline approval"
        ),
        Topic("packaging", "bảo vệ đầu cực chống đoản mạch", "terminal protection short circuit"),
    ),
    "battery_powered_electronics": (
        Topic("battery", "thiết bị điện tử loại pin Wh", "portable electronic devices battery"),
        Topic(
            "packaging",
            "tắt nguồn chống kích hoạt ngoài ý muốn",
            "switched off accidental activation",
        ),
    ),
    "liquids_gels_creams": (
        Topic(
            "volume",
            "dung tích từng vật chứa và tổng thể tích",
            "liquids container capacity total volume",
        ),
        Topic("packaging", "đóng gói chất lỏng chống rò rỉ", "leak-proof liquid packaging"),
    ),
    "perfume_cosmetics": (
        Topic(
            "volume",
            "mỹ phẩm dung tích từng chai và tổng thể tích",
            "cosmetics liquid container limits",
        ),
        Topic("packaging", "đóng gói đồ vệ sinh cá nhân", "toiletry articles packaging"),
    ),
    "aerosols_pressurized": (
        Topic("capacity", "bình xịt dung tích mục đích sử dụng", "aerosol quantity restrictions"),
        Topic(
            "packaging", "bình xịt bảo vệ van xả chống rò rỉ", "aerosol release valve protection"
        ),
    ),
    "alcoholic_beverages": (
        Topic(
            "volume",
            "đồ uống có cồn nồng độ tổng dung tích",
            "alcoholic beverages alcohol by volume limits",
        ),
        Topic("packaging", "bao bì bán lẻ niêm phong", "sealed retail packaging"),
    ),
    "sharp_objects": (
        Topic("blade", "vật sắc nhọn chiều dài lưỡi", "sharp objects blade length"),
        Topic("packaging", "bọc lưỡi cố định an toàn", "sheathed securely wrapped"),
    ),
    "medicines_medical_supplies": (
        Topic(
            "medical",
            "thuốc vật tư y tế đơn thuốc số lượng",
            "medication medical supplies prescription",
        ),
    ),
    "lighters_fuel": (
        Topic(
            "location", "bật lửa nhiên liệu mang theo người", "lighter fuel carried on the person"
        ),
    ),
    "food_biological": (Topic("packaging", "bao bì thực phẩm", "food packing specifications"),),
    "sports_work_equipment": (
        Topic(
            "special",
            "dụng cụ hành lý đặc biệt hạn mức phí",
            "equipment special baggage allowance fees",
        ),
    ),
    "mobility_personal_medical_devices": (
        Topic(
            "medical",
            "thiết bị hỗ trợ y tế chấp thuận trước",
            "mobility aids medical equipment approval",
        ),
    ),
}


# A confirmed category can be the only reliable label on an otherwise unknown item.
CATEGORY_TERMS = {
    "power_bank_spare_battery": "pin dự phòng pin rời spare batteries",
    "battery_powered_electronics": "thiết bị điện tử có pin portable electronic devices",
    "liquids_gels_creams": "chất lỏng gel kem liquids gels creams",
    "perfume_cosmetics": "nước hoa mỹ phẩm perfumes cosmetics",
    "aerosols_pressurized": "bình xịt bình áp suất aerosols",
    "alcoholic_beverages": "đồ uống có cồn alcoholic beverages",
    "sharp_objects": "vật sắc nhọn sharp objects",
    "medicines_medical_supplies": "thuốc vật tư y tế medical supplies",
    "lighters_fuel": "bật lửa nhiên liệu lighters fuel",
    "food_biological": "thực phẩm food",
    "sports_work_equipment": "dụng cụ thể thao nghề nghiệp sports equipment tools",
    "mobility_personal_medical_devices": "thiết bị hỗ trợ y tế mobility aids",
}


# A subtype can change the subject of a policy even within the same category.
SUBTYPE_TERMS = {
    "power_bank": "sạc dự phòng power bank",
    "spare_lithium_ion": "pin lithium ion rời spare lithium ion battery",
    "spare_lithium_metal": "pin lithium kim loại rời spare lithium metal battery",
    "dry_cell_battery": "pin khô dry cell battery",
    "smart_luggage": "vali thông minh smart luggage",
    "phone": "điện thoại mobile phone",
    "camera": "máy ảnh camera",
    "drone": "máy bay không người lái drone",
    "e_cigarette": "thuốc lá điện tử electronic cigarettes",
    "baby_milk": "sữa cho trẻ sơ sinh infant milk",
    "perfume": "nước hoa perfume",
    "scissors": "kéo scissors",
    "kitchen_knife": "dao bếp kitchen knife",
    "utility_knife": "dao rọc giấy box cutter",
    "liquid_medicine": "thuốc dạng lỏng liquid medicine",
    "needle_syringe": "kim tiêm syringe",
    "toiletry_aerosol": "bình xịt vệ sinh cá nhân toiletry aerosols",
    "defense_spray": "bình xịt tự vệ pepper spray",
    "strong_odor_food": "thực phẩm có mùi strong odour food",
    "fresh_seafood_meat": "hải sản thịt tươi fresh seafood meat",
    "dry_food": "thực phẩm khô dried food",
    "dry_ice_coolant": "đá khô dry ice",
    "golf_club": "gậy golf golf clubs",
    "powered_wheelchair": "xe lăn điện powered wheelchair",
}

ODOR = Topic("odour", "thực phẩm có mùi", "foods emitting unpleasant odour fermented foods")
FISH_SAUCE = "nước mắm fish sauce thực phẩm dạng lỏng"
INFANT_MILK = Topic("exception", "ngoại lệ sữa trẻ em", "infant formula exemption")


def _with_measurements(topic: Topic, item: Item) -> Topic:
    """Only enrich the relevant search. Keep broad carriage terms free of numbers."""
    facts = []
    if topic.purpose in ("battery", "capacity") and item.battery:
        facts.extend((item.battery.capacity_wh, item.battery.capacity_mah, item.battery.voltage_v))
    if topic.purpose in ("volume", "capacity") and item.liquid:
        facts.extend((item.liquid.container_volume_ml, item.liquid.total_volume_ml))
    if topic.purpose == "blade" and item.sharp:
        facts.append(item.sharp.blade_length_cm)
    values = dict.fromkeys(f"{a.value} {a.unit}" for a in facts if a.value is not None)
    return Topic(topic.purpose, " ".join((topic.vi, *values)), topic.en)


def item_terms(item: Item, *, with_infant: bool = False) -> tuple[str, tuple[Topic, ...]]:
    """Build search vocabulary from normalized fields, never the conversation text."""
    if item.classifications and all(c.needs_confirmation for c in item.classifications):
        return "", ()
    name = " ".join((item.normalized_name or "").split())
    terms = [name] if name else []
    topics: list[Topic] = []
    for classification in item.classifications:
        if classification.needs_confirmation:
            continue
        subtype = classification.subtype_id
        if subtype in SUBTYPE_TERMS:
            expansion = SUBTYPE_TERMS[subtype]
            if name and expansion.startswith(name + " "):
                expansion = expansion[len(name) + 1 :]
            terms.append(expansion)
        elif not name and classification.category_id in CATEGORY_TERMS:
            terms.append(CATEGORY_TERMS[classification.category_id])
        topics.extend(TOPICS.get(classification.category_id, ()))
        if subtype == "strong_odor_food":
            topics.append(ODOR)
        if subtype == "baby_milk":
            topics.append(INFANT_MILK)
        if subtype == "dry_ice_coolant":
            topics.append(Topic("weight", "đá khô khối lượng ghi nhãn", "dry ice weight marking"))

    # The liquid-condiment subtype includes products other than fish sauce.
    folded = "".join(c for c in normalize("NFD", name.casefold()) if not 0x300 <= ord(c) <= 0x36F)
    if " nuoc mam " in f" {folded} " or " fish sauce " in f" {folded} ":
        terms = [FISH_SAUCE]
        topics.extend((*TOPICS["liquids_gels_creams"], ODOR))
    if with_infant and name.casefold() in ("sữa", "milk"):
        topics.append(INFANT_MILK)

    if item.battery:
        battery = item.battery
        if battery.battery_chemistry.value:
            terms.append(battery.battery_chemistry.value)
        if battery.battery_removable.value is False:
            terms.append("pin không tháo rời non-removable battery")
        elif battery.battery_removable.value is True:
            terms.append("pin tháo rời removable battery")
    # Merge shared needs such as packaging across categories, retaining both sets of terms.
    merged: dict[str, Topic] = {}
    for topic in dict.fromkeys(topics):
        previous = merged.get(topic.purpose)
        if previous:
            topic = Topic(topic.purpose, f"{previous.vi} {topic.vi}", f"{previous.en} {topic.en}")
        merged[topic.purpose] = topic
    return " ".join(dict.fromkeys(terms)), tuple(
        _with_measurements(t, item) for t in merged.values()
    )
