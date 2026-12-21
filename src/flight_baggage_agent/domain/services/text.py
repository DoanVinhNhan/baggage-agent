"""Vietnamese lexical helpers. Offsets refer to the original input."""

import re
import unicodedata
from dataclasses import dataclass


def fold(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower()).replace("đ", "d")
    return "".join(ch for ch in text if not unicodedata.combining(ch))


@dataclass(frozen=True)
class Token:
    word: str
    start: int
    end: int


def tokens(text: str) -> list[Token]:
    return [
        Token(fold(m[0]), m.start(), m.end())
        for m in re.finditer(r"[\w\u0300-\u036f]+", text)
    ]


# Keep decimal commas. A conjunction may join properties instead of items.
SEPARATOR = re.compile(r"(?<!\d),|,(?!\d)|[;+\n]|\b(?:va(?! li\b)|voi|cung|and)\b")
NUMBERS = {
    "mot": 1,
    "hai": 2,
    "ba": 3,
    "bon": 4,
    "nam": 5,
    "sau": 6,
    "bay": 7,
    "tam": 8,
    "chin": 9,
    "muoi": 10,
}
COUNT = r"(?<![\w.,+-])(\d+|" + "|".join(NUMBERS) + r")\s+"
