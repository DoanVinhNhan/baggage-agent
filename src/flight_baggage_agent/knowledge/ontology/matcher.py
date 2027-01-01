"""Bilingual (Vietnamese diacritic/no-diacritic & English) ontology matcher."""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from flight_baggage_agent.knowledge.ontology.normalizer_vi import (
    ExtractedMeasurement,
    extract_measurements,
    normalize_vietnamese_text,
)


class OntologyCategory(BaseModel):
    model_config = ConfigDict(frozen=True)

    category_id: str
    display_name_vi: str
    display_name_en: str
    decision_attributes: list[str] = Field(default_factory=list)
    canonical_terms: list[str] = Field(default_factory=list)
    aliases_vi: list[str] = Field(default_factory=list)
    aliases_en: list[str] = Field(default_factory=list)
    subtypes: list[str] = Field(default_factory=list)


class OntologySpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    ontology_version: str
    source_basis: str
    categories: list[OntologyCategory]


class OntologyMatch(BaseModel):
    model_config = ConfigDict(frozen=True)

    raw_span: str
    category_id: str
    display_name_vi: str
    matched_alias: str
    match_type: str  # "exact_alias" | "accent_folded_alias" | "token_overlap"
    confidence: float = Field(ge=0.0, le=1.0)
    needs_confirmation: bool
    decision_attributes: list[str] = Field(default_factory=list)
    extracted_measurements: list[dict[str, object]] = Field(default_factory=list)


class _AliasEntry:
    __slots__ = ("alias_raw", "alias_norm", "alias_folded", "category", "word_count")

    def __init__(self, alias_raw: str, category: OntologyCategory) -> None:
        norm = normalize_vietnamese_text(alias_raw)
        self.alias_raw = alias_raw
        self.alias_norm = norm.normalized
        self.alias_folded = norm.folded
        self.category = category
        self.word_count = len(norm.folded.split())


def _boundary_pattern(phrase: str) -> re.Pattern[str]:
    escaped = re.escape(phrase)
    return re.compile(rf"(?<!\w){escaped}(?!\w)", re.UNICODE)


class OntologyMatcher:
    """Matches free-text Vietnamese/English item mentions against ontology_v0."""

    def __init__(self, spec: OntologySpec) -> None:
        self.spec = spec
        self._categories_by_id = {c.category_id: c for c in spec.categories}
        entries: list[_AliasEntry] = []
        for cat in spec.categories:
            seen_local: set[str] = set()
            for alias in [*cat.canonical_terms, *cat.aliases_vi, *cat.aliases_en]:
                key = normalize_vietnamese_text(alias).folded
                if key and key not in seen_local:
                    seen_local.add(key)
                    entries.append(_AliasEntry(alias, cat))
        # Longest phrases first so "dao rọc giấy" beats "dao" and "cục sạc dự phòng" beats shorter spans.
        self._entries = sorted(
            entries,
            key=lambda e: (e.word_count, len(e.alias_folded)),
            reverse=True,
        )

    @classmethod
    def from_json(cls, path: Path) -> OntologyMatcher:
        spec = OntologySpec.model_validate_json(path.read_text(encoding="utf-8"))
        return cls(spec)

    def get_category(self, category_id: str) -> OntologyCategory | None:
        return self._categories_by_id.get(category_id)

    def match_text(self, raw_text: str) -> list[OntologyMatch]:
        """Extract one or more candidate item categories from free Vietnamese/English text."""
        norm = normalize_vietnamese_text(raw_text)
        measurements = extract_measurements(raw_text)
        meas_dicts = [{"value": m.value, "unit": m.unit, "raw": m.raw} for m in measurements]

        occupied_folded_spans: list[tuple[int, int]] = []
        found_items: list[tuple[int, OntologyMatch]] = []
        matched_categories: set[str] = set()

        def _overlaps(start: int, end: int) -> bool:
            return any(not (end <= s or start >= e) for s, e in occupied_folded_spans)

        # Pass 1 & 2: Exact diacritic match (conf=0.95) and accent-folded match (conf=0.88).
        for entry in self._entries:
            exact_pat = _boundary_pattern(entry.alias_norm)
            exact_m = exact_pat.search(norm.normalized)
            folded_pat = _boundary_pattern(entry.alias_folded)
            folded_m = folded_pat.search(norm.folded)

            if folded_m is None:
                continue
            span = (folded_m.start(), folded_m.end())
            if _overlaps(*span):
                continue

            if exact_m is not None:
                match_type = "exact_alias"
                confidence = 0.95
                needs_conf = False
            else:
                match_type = "accent_folded_alias"
                confidence = 0.88
                # Short 1-word no-accent matches can be ambiguous, ask user to confirm if 1 word.
                needs_conf = entry.word_count == 1

            occupied_folded_spans.append(span)
            if entry.category.category_id in matched_categories:
                continue
            matched_categories.add(entry.category.category_id)
            found_items.append(
                (
                    span[0],
                    OntologyMatch(
                        raw_span=folded_m.group(0),
                        category_id=entry.category.category_id,
                        display_name_vi=entry.category.display_name_vi,
                        matched_alias=entry.alias_raw,
                        match_type=match_type,
                        confidence=confidence,
                        needs_confirmation=needs_conf,
                        decision_attributes=list(entry.category.decision_attributes),
                        extracted_measurements=meas_dicts,
                    ),
                )
            )

        if found_items:
            found_items.sort(key=lambda pair: pair[0])
            return [m for _, m in found_items]

        # Pass 3: Multi-token overlap fallback (requires >= 2 shared tokens, always needs_confirmation=True).
        query_tokens = set(norm.folded.split())
        best_cat: OntologyCategory | None = None
        best_score = 0.0
        best_alias = ""
        for entry in self._entries:
            alias_tokens = set(entry.alias_folded.split())
            if len(alias_tokens) < 2:
                continue
            shared = query_tokens & alias_tokens
            if len(shared) < 2:
                continue
            overlap = len(shared) / len(alias_tokens)
            if overlap >= 0.6 and overlap > best_score:
                best_score = overlap
                best_cat = entry.category
                best_alias = entry.alias_raw

        if best_cat is not None:
            return [
                OntologyMatch(
                    raw_span=norm.raw,
                    category_id=best_cat.category_id,
                    display_name_vi=best_cat.display_name_vi,
                    matched_alias=best_alias,
                    match_type="token_overlap",
                    confidence=round(min(0.75, 0.45 + 0.3 * best_score), 2),
                    needs_confirmation=True,
                    decision_attributes=list(best_cat.decision_attributes),
                    extracted_measurements=meas_dicts,
                )
            ]

        return []

    def expand_query_terms(self, query_text: str, *, reliable_only: bool = False) -> list[str]:
        """Return canonical Vietnamese/English keywords to boost BM25 retrieval recall."""
        matches = self.match_text(query_text)
        terms: list[str] = []
        seen: set[str] = set()
        for m in matches:
            if reliable_only and (m.needs_confirmation or m.match_type == "token_overlap"):
                continue
            cat = self.get_category(m.category_id)
            if cat is None:
                continue
            for term in [cat.display_name_vi, *cat.canonical_terms]:
                if term not in seen:
                    seen.add(term)
                    terms.append(term)
        return terms
