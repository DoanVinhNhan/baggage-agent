"""Parse measurements without guessing a packing assignment or a voltage."""

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from ..models.attribute import AttributeState, Quantity
from .text import COUNT, NUMBERS, fold

_THOUSANDS = r"[1-9]\d{0,2}(?:[. \u00a0\u202f]\d{3})+"
NUMBER = rf"(?:{_THOUSANDS}|\d+(?:[.,]\d+)?)"
MEASUREMENT = re.compile(
    rf"(?<![\w.,+-])(?P<value>-?{NUMBER})\s*"
    r"(?P<unit>mah|ah|wh|v|ml|lit|l|kg|gam|g|cm|mm|do\b|%)(?!\w)"
)
_UNITS = {
    "mah": ("mAh", "1"),
    "ah": ("mAh", "1000"),
    "wh": ("Wh", "1"),
    "v": ("V", "1"),
    "ml": ("ml", "1"),
    "lit": ("ml", "1000"),
    "l": ("ml", "1000"),
    "kg": ("kg", "1"),
    "gam": ("kg", "0.001"),
    "g": ("kg", "0.001"),
    "cm": ("cm", "1"),
    "mm": ("cm", "0.1"),
    "do": ("%", "1"),
    "%": ("%", "1"),
}
_QUANTITY = re.compile(
    COUNT + r"(?:(?:chai|lo|binh|hop|cai|cuc|vien|chiec|con|can|lon)\s+)?$"
)
BAG = re.compile(
    r"\b(?:vali(?! thong minh)|va li|ba lo|balo|(?<!dieu )(?<!so )kien(?: hanh ly)?|"
    r"tui gay golf|tui xach)\b"
)


def weight_scope(before: str) -> Literal["total", "piece", "item"]:
    """Use the same owner in the item and piece parsers to avoid double counting."""
    if re.search(r"\btong(?: cong| trong luong| khoi luong| can nang)?\s*$", before):
        return "total"
    bags = list(BAG.finditer(before))
    if bags and not re.search(r"\b(?:chua|gom|co)\b", before[bags[-1].end() :]):
        return "piece"
    if re.search(
        r"\bhanh ly(?: ky gui| ki gui| xach tay)?(?: cua toi)?(?: nang)?\s*$", before
    ):
        return "piece"
    return "item"


@dataclass(frozen=True)
class Measure:
    value: Decimal
    unit: str
    raw: str
    start: int
    end: int


def number(text: str) -> Decimal:
    if re.fullmatch(rf"-?{_THOUSANDS}", text):
        return Decimal(re.sub(r"[.\s]", "", text))
    return Decimal(text.replace(",", "."))


def measures(text: str) -> list[Measure]:
    # Callers pass NFC text, so folding keeps the same codepoint offsets.
    result = []
    for match in MEASUREMENT.finditer(fold(text)):
        unit, factor = _UNITS[match["unit"]]
        raw_number = match["value"]
        # English labels often group thousands in mAh, while 0,075 l is a decimal.
        if match["unit"] == "mah" and re.fullmatch(r"-?[1-9]\d{0,2},\d{3}", raw_number):
            raw_number = raw_number.replace(",", "")
        amount = number(raw_number) * Decimal(factor)
        start, end = match.span()
        result.append(Measure(amount, unit, text[start:end], start, end))
    return result


def quantity(prefix: str) -> Quantity:
    match = _QUANTITY.search(fold(prefix))
    if not match:
        return Quantity()
    token = match[1]
    raw = prefix[match.start(1) : match.end(1)]
    # "Tôi bay Vietjet" and "Tôi bay ...": avoid treating the verb as seven.
    if raw.lower() in {"bay", "bây", "sau"}:
        return Quantity()
    value = int(token) if token.isdecimal() and len(token) < 10 else NUMBERS.get(token)
    if not value:
        return Quantity()
    return Quantity(
        value=value, state=AttributeState.PROVIDED, raw_value=raw, source="user"
    )
