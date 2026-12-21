"""Identify the scope requested by the passenger, independently of item category."""

import re

from ..models.intent import BaggageType, Intent
from .text import fold


def _scopes(text: str) -> tuple[bool, bool]:
    # "Máy tính xách tay" is an item name, even in a checked bag query.
    value = re.sub(r"\bmay tinh xach tay\b", "laptop", fold(text))
    cabin = re.search(r"\b(?:xach tay|cabin|carry[ -]?on|hand baggage)\b", value)
    checked = re.search(
        r"\b(?:ki gui|ky gui|ki goi|ky goi|checked(?: baggage| luggage)?)\b", value
    )
    return bool(cabin), bool(checked)


def baggage_kind(text: str) -> BaggageType | None:
    cabin, checked = _scopes(text)
    if cabin == checked:
        return None
    return BaggageType.CABIN if cabin else BaggageType.CHECKED


def classify_intent(
    text: str, item_count: int, hint: Intent | None = None
) -> Intent | None:
    kind = baggage_kind(text)
    if kind is None:
        return None if any(_scopes(text)) else hint
    if hint:
        return hint if hint.baggage_type == kind else None
    value = re.sub(r"\bvali thong minh\b", "smart luggage", fold(text))
    # A bag mentioned only to locate a single item does not imply a full check.
    bag = re.search(
        r"\b(?:vali|va li|ba lo|balo|kien|hanh ly|tui gay golf|tui xach)\b", value
    )
    whole = (
        item_count > 1
        or (not item_count and bag)
        or re.search(
            r"\b(?:toan bo|tong hanh ly|han muc|qua cuoc|so kien|tong ba chieu|"
            r"tui gay golf|nhac cu|dan guitar|tinh phi|tat ca|kiem tra vali|"
            r"\d+ (?:binh|chai|lo) .+ trong hanh ly)\b",
            value,
        )
        or re.search(
            r"\b(?:vali|va li|ba lo|balo|tui xach|hanh ly)\b[^,;]{0,32}\b"
            r"(?:co(?! duoc| can| the| dinh| phai)|gom|dung|chua)\b",
            value,
        )
        or re.search(r"\b(?:vali|va li|ba lo|balo|tui xach)\b.{0,25}\d\s*kg\b", value)
    )
    if kind == BaggageType.CABIN:
        return Intent.CHECK_CABIN_BAGGAGE if whole else Intent.CHECK_CABIN_ITEM
    return Intent.CHECK_CHECKED_BAGGAGE if whole else Intent.CHECK_CHECKED_ITEM
