"""Vietnamese & English text normalization and measurement extraction preserving raw input."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_COMBINING_MARK_RE = re.compile(r"[\u0300-\u036f]")
_WHITESPACE_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\s%/.-]+", re.UNICODE)
_TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)

# Handles Vietnamese thousands dots (20.000 mAh) and decimal commas/dots (1,5 l | 2.5 kg | 100Wh)
_MEASUREMENT_RE = re.compile(
    r"(?<!\w)(\d{1,3}(?:\.\d{3})+|\d+(?:[.,]\d+)?)\s*"
    r"(mAh|Ah|Wh|V|ml|l|lít|lit|kg|g|gam|cm|mm|%|độ|do)\b",
    re.IGNORECASE,
)

_UNIT_CANONICAL: dict[str, str] = {
    "mah": "mAh",
    "ah": "Ah",
    "wh": "Wh",
    "v": "V",
    "ml": "ml",
    "l": "l",
    "lít": "l",
    "lit": "l",
    "kg": "kg",
    "g": "g",
    "gam": "g",
    "cm": "cm",
    "mm": "mm",
    "%": "%",
    "độ": "%",
    "do": "%",
}


@dataclass(frozen=True)
class ExtractedMeasurement:
    value: float
    unit: str
    raw: str


@dataclass(frozen=True)
class NormalizedText:
    raw: str
    normalized: str
    folded: str


def fold_vietnamese_accents(text: str) -> str:
    """Strip Vietnamese diacritics and map đ/Đ -> d/D deterministically."""
    nfc = unicodedata.normalize("NFC", text)
    mapped = nfc.replace("đ", "d").replace("Đ", "D")
    nfd = unicodedata.normalize("NFD", mapped)
    stripped = _COMBINING_MARK_RE.sub("", nfd)
    return unicodedata.normalize("NFC", stripped)


def normalize_vietnamese_text(raw_text: str) -> NormalizedText:
    """Normalize text while always preserving the original ``raw_text``."""
    nfc = unicodedata.normalize("NFC", raw_text).lower()
    cleaned = _PUNCT_RE.sub(" ", nfc)
    normalized = _WHITESPACE_RE.sub(" ", cleaned).strip()
    folded = _WHITESPACE_RE.sub(" ", fold_vietnamese_accents(normalized)).strip()
    return NormalizedText(raw=raw_text, normalized=normalized, folded=folded)


def _parse_vn_number(num_str: str) -> float:
    # "20.000" -> 20000.0; "2,5" -> 2.5; "1.5" -> 1.5
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", num_str):
        return float(num_str.replace(".", ""))
    return float(num_str.replace(",", "."))


def extract_measurements(raw_text: str) -> list[ExtractedMeasurement]:
    """Extract normalized numeric measurements (Wh, mAh, ml, kg, cm, %) keeping raw spans."""
    results: list[ExtractedMeasurement] = []
    for match in _MEASUREMENT_RE.finditer(raw_text):
        num_raw, unit_raw = match.group(1), match.group(2)
        value = _parse_vn_number(num_raw)
        unit = _UNIT_CANONICAL.get(unit_raw.lower(), unit_raw)
        results.append(ExtractedMeasurement(value=value, unit=unit, raw=match.group(0).strip()))
    return results


def tokenize_bilingual(text: str) -> list[str]:
    """Produce dual tokens (accent-preserved + accent-folded) for high-recall Vietnamese search."""
    norm = normalize_vietnamese_text(text)
    accent_tokens = re.findall(r"[^\W_]+", norm.normalized, flags=re.UNICODE)
    folded_tokens = _TOKEN_RE.findall(norm.folded)
    seen: set[str] = set()
    ordered: list[str] = []
    for tok in [*accent_tokens, *folded_tokens]:
        if tok not in seen:
            seen.add(tok)
            ordered.append(tok)
    return ordered
