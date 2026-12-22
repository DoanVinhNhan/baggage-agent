"""Build a bounded, citation-addressable view of a single retrieval result."""

import json
from dataclasses import dataclass
from datetime import date

from flight_baggage_agent.application.orchestrators.query_generator import (
    baggage_facts,
    known_facts,
)
from flight_baggage_agent.application.orchestrators.retrieval_executor import RetrievalResult
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.input import NormalizedInput
from flight_baggage_agent.domain.models.retrieval import EvidenceNeed
from flight_baggage_agent.domain.models.trip import FlightSegment, Trip

# Keep complete passages, including exceptions at the end. Balance across needs.
MAX_CHUNKS = 40
MAX_TEXT = 60_000


@dataclass(frozen=True)
class AnswerContext:
    message: str
    sources: dict[str, Evidence]
    refs: dict[str, set[str]]
    decisive: dict[str, set[str]]
    truncated: bool


def _facts(context: NormalizedInput) -> dict:
    facts = baggage_facts(context)
    trip = context.effective_trip or Trip()
    facts["route_type"] = trip.route_type
    facts["segments"] = []
    for leg in trip.segments:
        data = leg.model_dump(
            include={
                "segment_id": True,
                "departure_date": True,
                "operating_carrier": True,
                "cabin_class": True,
                "fare_family": True,
                "origin": {"airport", "country"},
                "destination": {"airport", "country"},
            },
            exclude_none=True,
        )
        if leg.purchased_allowance:
            data["purchased_allowance"] = known_facts(leg.purchased_allowance)
        facts["segments"].append(data)
    if "baggage" in facts:
        facts["baggage"]["pieces_complete"] = context.baggage.pieces_complete
        for row, piece in zip(facts["baggage"]["pieces"], context.baggage.pieces, strict=True):
            row["contents_complete"] = piece.contents_complete
    return facts


def _eligible(
    source: Evidence, need: EvidenceNeed, leg: FlightSegment | None, context: NormalizedInput
) -> tuple[bool, bool]:
    """Return whether the passage is safe to send and whether its scope is established."""
    if (
        not source.public_for_llm
        or source.authority_tier == 5
        or source.verification_status == "synthetic_test_fixture"
        or source.effective_status != "active"
        or source.baggage_scope not in ("both", context.intent.baggage_type)
        or (source.segment_id and source.segment_id != need.segment_id)
    ):
        return False, False
    query = need.queries[0]
    day = (leg.departure_date if leg else None) or query.flight_date or date.today()
    if (source.effective_from and source.effective_from > day) or (
        source.effective_to and source.effective_to < day
    ):
        return False, False
    operator = leg.operating_carrier if leg else None
    place = (leg.destination if need.purpose == "import" else leg.origin) if leg else None
    country = (place.country if place else None) or query.country
    airport = place.airport if place else None
    route = context.effective_trip.route_type if context.effective_trip else None
    if need.purpose == "transit":
        route = "transit"
    elif leg and leg.origin and leg.destination and leg.origin.country and leg.destination.country:
        route = "domestic" if leg.origin.country == leg.destination.country else "international"
    decisive = source.verification_status == "verified" and not source.review_overdue
    if source.authority_tier == 4:
        decisive = False
    if "airline_policy" in query.doc_categories and not operator:
        decisive = False
    scopes = (
        (operator, source.carriers),
        (airport, source.airports),
        (country, () if "INTL" in source.countries else source.countries),
        (
            route,
            ()
            if {"domestic", "international", "transit"}.issubset(source.route_types)
            else source.route_types,
        ),
    )
    for actual, allowed in scopes:
        if not allowed:
            continue
        if not actual or actual == "mixed":
            decisive = False
        elif actual not in allowed:
            return False, False
    return True, decisive


def build_answer_context(result: RetrievalResult) -> AnswerContext:
    context = result.plan.normalized_input
    facts = _facts(context)
    trip = context.effective_trip or Trip()
    legs = {s.segment_id: s for s in trip.segments}
    needs = result.plan.needs
    refs = {n.need_id: set() for n in needs}
    decisive = {n.need_id: set() for n in needs}
    candidates = {n.need_id: result.evidence_for(n.need_id) for n in needs}
    selected: dict[str, Evidence] = {}
    aliases: dict[str, str] = {}
    remaining = MAX_TEXT
    truncated = False
    for rank in range(max(map(len, candidates.values()), default=0)):
        for need in needs:
            rows = candidates[need.need_id]
            if rank >= len(rows):
                continue
            evidence = rows[rank]
            usable, firm = _eligible(evidence, need, legs.get(need.segment_id), context)
            if not usable:
                continue
            ref = aliases.get(evidence.evidence_id)
            if ref is None:
                if len(selected) >= MAX_CHUNKS or len(evidence.excerpt) > remaining:
                    truncated = True
                    continue
                ref = f"C{len(selected) + 1}"
                selected[ref] = evidence
                aliases[evidence.evidence_id] = ref
                remaining -= len(evidence.excerpt)
            refs[need.need_id].add(ref)
            if firm:
                decisive[need.need_id].add(ref)
    payload = {
        "facts": facts,
        "needs": [
            {
                **n.model_dump(exclude={"queries", "broader_query"}, exclude_none=True),
                "refs": sorted(refs[n.need_id]),
                "decisive_refs": sorted(decisive[n.need_id]),
            }
            for n in needs
        ],
        "chunks": {
            ref: {
                **e.model_dump(
                    include={
                        "title",
                        "publisher",
                        "version",
                        "locator",
                        "baggage_scope",
                        "effective_from",
                        "effective_to",
                        "verification_status",
                        "authority_tier",
                        "review_overdue",
                        "carriers",
                        "countries",
                        "airports",
                        "route_types",
                    },
                    exclude_none=True,
                ),
                "text": e.excerpt,
            }
            for ref, e in selected.items()
        },
        "truncated": truncated,
    }
    return AnswerContext(
        json.dumps(payload, ensure_ascii=False, default=str, separators=(",", ":")),
        selected,
        refs,
        decisive,
        truncated,
    )
