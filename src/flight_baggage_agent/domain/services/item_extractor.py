"""Match every occurrence against an injected ontology, preserving original spans."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from ..models.category import ItemClassification
from .text import fold, tokens


class Category(Protocol):
    category_id: str
    canonical_terms: list[str]
    aliases_vi: list[str]
    aliases_en: list[str]
    subtypes: list[str]
    decision_attributes: list[str]


class Ontology(Protocol):
    ontology_version: str

    @property
    def categories(self) -> Sequence[Category]: ...


class Classifier(Protocol):
    @property
    def spec(self) -> Ontology: ...


@dataclass(frozen=True)
class Mention:
    start: int
    end: int
    name: str
    classifications: tuple[ItemClassification, ...]


# Only specialize related aliases when their category exists in the supplied ontology.
# Subtypes are checked against the current version instead of creating new IDs.
POWER = "power_bank_spare_battery"
DEVICE = "battery_powered_electronics"
LIQUID = "liquids_gels_creams"
PERFUME = "perfume_cosmetics"
AEROSOL = "aerosols_pressurized"
ALCOHOL = "alcoholic_beverages"
SHARP = "sharp_objects"
FOOD = "food_biological"
MEDICAL = "mobility_personal_medical_devices"
SPORT = "sports_work_equipment"

# (canonical name, primary category, subtype, equivalent names)
_SPECIALTIES = (
    (
        "pin dự phòng",
        POWER,
        "power_bank",
        "cục pin dự phòng|pin sạc dự phòng|sạc dự phòng|cục sạc dự phòng|power bank|powerbank|portable charger",
    ),
    (
        "pin lithium rời",
        POWER,
        None,
        "pin lithium rời của máy ảnh|spare lithium battery",
    ),
    ("pin lithium-ion rời", POWER, "spare_lithium_ion", "pin li-ion rời"),
    ("vali thông minh", DEVICE, "smart_luggage", "smart luggage"),
    ("laptop", DEVICE, "laptop", "máy tính xách tay"),
    ("điện thoại", DEVICE, "phone", "smartphone"),
    ("máy ảnh", DEVICE, "camera", "camera"),
    ("flycam", DEVICE, "drone", "drone"),
    ("thuốc lá điện tử", DEVICE, "e_cigarette", "vape|e-cigarette"),
    ("nước mắm", LIQUID, "condiment_liquid", "fish sauce"),
    ("dầu gội", LIQUID, "toiletry_liquid_gel", "shampoo"),
    ("sữa", LIQUID, None, "bình sữa|sữa em bé|sữa cho trẻ sơ sinh"),
    (
        "nước hoa",
        PERFUME,
        "perfume",
        "chai nước hoa|lọ nước hoa|dầu thơm|perfume|cologne",
    ),
    (
        "xịt khử mùi",
        AEROSOL,
        "toiletry_aerosol",
        "chai xịt khử mùi|bình xịt khử mùi|xịt khử mùi dạng aerosol|deodorant spray",
    ),
    ("keo xịt tóc", AEROSOL, "toiletry_aerosol", "chai xịt tóc|xịt tóc|hairspray"),
    ("rượu", ALCOHOL, None, "chai rượu|liquor"),
    ("rượu vang", ALCOHOL, "wine", "chai rượu vang|wine"),
    ("bia", ALCOHOL, "beer", "lon bia|thùng bia|beer"),
    ("kéo", SHARP, "scissors", "scissors|cây kéo"),
    (
        "dao làm bếp",
        SHARP,
        "kitchen_knife",
        "dao bếp|con dao làm bếp|con dao bếp|kitchen knife",
    ),
    ("dao rọc giấy", SHARP, "utility_knife", "box cutter"),
    ("bật lửa gas", "lighters_fuel", None, "quẹt gas"),
    ("xe lăn điện", MEDICAL, "powered_wheelchair", "electric wheelchair"),
    ("bình oxy y tế", MEDICAL, None, "bình ôxy y tế"),
    (
        "đá khô",
        FOOD,
        "dry_ice_coolant",
        "dry ice|đá khô dùng bảo quản thuốc|đá khô bảo quản thuốc",
    ),
    ("thịt khô", FOOD, "dry_food", "dried meat"),
    ("trái cây tươi", FOOD, None, "hoa quả tươi|fresh fruit"),
    ("gậy golf", SPORT, "golf_club", "golf club|túi gậy golf"),
)
# Common typos are candidates requiring confirmation. No unconstrained fuzzy matches.
_TYPOS = {
    "sac du phog": "sac du phong",
    "sac du phon": "sac du phong",
    "pin du phog": "pin du phong",
    "nuoc hoaa": "nuoc hoa",
    "nuoc mamn": "nuoc mam",
}


def _key(alias: str) -> str:
    return " ".join(t.word for t in tokens(alias))


class ItemExtractor:
    def __init__(self, matcher: Classifier) -> None:
        self.source = f"ontology-{matcher.spec.ontology_version}"
        self.categories = {c.category_id: c for c in matcher.spec.categories}
        self.aliases: dict[str, tuple[str, str, str | None, str]] = {}
        for cat in matcher.spec.categories:
            for term in (*cat.canonical_terms, *cat.aliases_vi, *cat.aliases_en):
                self.aliases.setdefault(_key(term), (term, cat.category_id, None, term))
        for name, category, subtype, aliases in _SPECIALTIES:
            if category not in self.categories:
                continue
            if subtype not in self.categories[category].subtypes:
                subtype = None
            for alias in (name, *aliases.split("|")):
                self.aliases[_key(alias)] = (name, category, subtype, alias)
        self.width = max((len(k.split()) for k in self.aliases), default=1)

    def extract(self, text: str) -> list[Mention]:
        parts = tokens(text)
        found: list[Mention] = []
        i = 0
        while i < len(parts):
            start = parts[i].start
            for j in range(min(len(parts), i + self.width), i, -1):
                end = parts[j - 1].end
                raw = text[start:end]
                if re.search(r"[,;+\n]", raw):
                    continue
                key = " ".join(p.word for p in parts[i:j])
                entry = self.aliases.get(key)
                typo = entry is None and key in _TYPOS
                if typo:
                    entry = self.aliases.get(_TYPOS[key])
                if not entry:
                    continue
                name, category, subtype, alias = entry
                if key == "thuoc" and i > 0 and parts[i - 1].word == "kich":
                    continue
                if key == "nang" and re.match(
                    r"\s*\d+[.,]?\d*\s*(?:kg|g)\b", fold(text[end:])
                ):
                    continue
                # An explicitly accented spelling overrides a merely folded match:
                # "thước" and "thuốc", "nặng" and "nạng", "điểm" and "diêm".
                if not typo and any(
                    fold(word) != word and word != expected
                    for word, expected in zip(
                        re.findall(r"\w+", raw.lower()),
                        re.findall(r"\w+", alias.lower()),
                    )
                ):
                    continue
                if category == AEROSOL:
                    extra = re.match(r"\s+dang\s+aerosol\b", fold(text[end:]))
                    if extra:
                        end += extra.end()
                        while j < len(parts) and parts[j].start < end:
                            j += 1
                exact = alias.lower() == raw.lower()
                method = "typo" if typo else "alias" if exact else "accent_folded_alias"
                matches = [
                    ItemClassification(
                        category_id=category,
                        subtype_id=subtype,
                        source=self.source,
                        method=method,
                        confidence=0.65 if typo else 0.95 if exact else 0.88,
                        needs_confirmation=typo or (not exact and j == i + 1),
                    )
                ]
                secondary = {"nước mắm": FOOD, "nước hoa": LIQUID}.get(name)
                if secondary in self.categories and secondary != category:
                    matches.append(
                        ItemClassification(
                            category_id=secondary,
                            method="domain_mapping",
                            source=f"{self.source}/related-category",
                            confidence=matches[0].confidence,
                            needs_confirmation=matches[0].needs_confirmation,
                        )
                    )
                found.append(Mention(start, end, name, tuple(matches)))
                i = j
                break
            else:
                i += 1
        return found
