"""Expose only in-scope passages, with stable handles for this turn."""

import re
from dataclasses import dataclass
from datetime import date

from flight_baggage_agent.application.ports.agent import Library, WebSearch
from flight_baggage_agent.application.queries.agent_tools import Query
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.retrieval import SearchQuery
from flight_baggage_agent.domain.models.trip import FlightSegment, Trip

SCOPES = {
    "airline": ("airline_policy",),
    "regulation": ("international_regulation", "national_law_security"),
    "customs": ("airport_customs", "national_law_security"),
}

PRIVATE = re.compile(
    r"(?i)\b(?:pnr|mã đặt chỗ|booking (?:code|reference)|hộ chiếu|passport|api[_ ]?key|bearer)\b\s*[:=]?\s*[\w.-]+|[\w.+-]+@[\w.-]+|(?:\+?\d[ .-]?){9,}|AIza[\w-]{20,}|sk-or-v1-[\w-]+"
)


def redact(text: str) -> str:
    return PRIVATE.sub("…", text)


def segment(trip: Trip, key: str | None) -> FlightSegment | None:
    if key is None and not trip.segments:
        return None
    if key is None and len(trip.segments) == 1:
        return trip.segments[0]
    for leg in trip.segments:
        if leg.segment_id == key:
            return leg
    raise ValueError("Cần chọn đúng segment_id trong hành trình.")


@dataclass(frozen=True)
class Citation:
    title: str
    locator: str
    url: str
    advisory: bool
    chunk_id: str = ""
    query: SearchQuery | None = None
    leg: FlightSegment | None = None
    version: str = ""


def applicable(e: Evidence, q: SearchQuery, leg: FlightSegment | None, trip: Trip) -> bool:
    if (
        not e.public_for_llm
        or e.authority_tier == 5
        or e.verification_status == "synthetic_test_fixture"
        or e.effective_status != "active"
        or e.baggage_scope not in ("both", q.baggage_type)
    ):
        return False
    day = q.flight_date or date.today()
    if (e.effective_from and day < e.effective_from) or (e.effective_to and day > e.effective_to):
        return False
    if q.carrier and e.carriers and q.carrier not in e.carriers:
        return False
    if q.country and e.countries and "INTL" not in e.countries and q.country not in e.countries:
        return False
    route, airport = _location(q, leg, trip)
    if airport and e.airports and airport not in e.airports:
        return False
    return not (route and e.route_types and route not in e.route_types)


def _location(q: SearchQuery, leg: FlightSegment | None, trip: Trip):
    route = trip.route_type if trip.route_type != "mixed" else None
    point = None
    if leg:
        point = leg.destination if q.doc_categories == SCOPES["customs"] else leg.origin
        if leg.origin and leg.destination and leg.origin.country and leg.destination.country:
            route = "domestic" if leg.origin.country == leg.destination.country else "international"
    return route, point.airport if point else None


class Sources:
    def __init__(self, library: Library, trip: Trip, k: int, web: WebSearch | None):
        self.library = library
        self.trip = trip
        self.k = k
        self.web = web
        self.refs: dict[str, Citation] = {}
        self.cache = {}
        self.remaining = 60000
        self.trace = []

    def add(self, hits, q, leg):
        rows = []
        route, airport = _location(q, leg, self.trip)
        for e in hits:
            if not applicable(e, q, leg, self.trip):
                continue
            advisory = (
                e.verification_status != "verified"
                or e.review_overdue
                or e.authority_tier >= 4
                or bool(e.carriers and (not leg or not leg.operating_carrier))
                or bool(e.countries and "INTL" not in e.countries and not q.country)
                or bool(e.airports and not airport)
                or bool(e.route_types and len(e.route_types) < 3 and not route)
            )
            scope = q.model_copy(update={"query_text": "context"})
            citation = Citation(
                e.title, e.locator, str(e.url or ""), advisory, e.chunk_id, scope, leg, e.version
            )
            existing = next((key for key, val in self.refs.items() if val == citation), None)
            if existing:
                rows.append({"ref": existing, "already_shown": True})
                continue
            if len(self.refs) >= 40 or len(e.excerpt) > self.remaining:
                rows.append({"skipped": "Giới hạn ngữ cảnh."})
                break
            self.remaining -= len(e.excerpt)
            ref = f"S{len(self.refs) + 1}"
            self.refs[ref] = citation
            rows.append(
                {
                    "ref": ref,
                    "advisory": advisory,
                    "chunk_id": e.chunk_id,
                    "text": e.excerpt,
                    **e.model_dump(
                        mode="json",
                        include={
                            "title",
                            "publisher",
                            "locator",
                            "version",
                            "carriers",
                            "countries",
                            "route_types",
                            "airports",
                            "baggage_scope",
                            "effective_from",
                            "effective_to",
                            "verification_status",
                            "review_overdue",
                        },
                        exclude_none=True,
                    ),
                }
            )
        return rows

    def search(self, request: Query):
        leg = segment(self.trip, request.segment_id)
        point = (leg.destination if request.scope == "customs" else leg.origin) if leg else None

        def resolve(fixed, proposed):
            if fixed and proposed and fixed != proposed:
                raise ValueError("Bộ lọc mâu thuẫn với chặng bay.")
            return fixed or proposed

        query = SearchQuery(
            query_id="agent",
            query_text=request.query,
            baggage_type=request.baggage_type,
            carrier=resolve(leg and leg.operating_carrier, request.carrier),
            country=resolve(point and point.country, request.country),
            flight_date=resolve(leg and leg.departure_date, request.flight_date),
            top_k=self.k,
            **({"doc_categories": SCOPES[request.scope]} if request.scope in SCOPES else {}),
        )
        key = (query, request.segment_id)
        if key in self.cache:
            return {"repeated": True, "refs": self.cache[key]}
        if len(self.cache) >= 8:
            raise ValueError("Đã dùng hết tám lượt tra cứu.")
        result = self.library.search(query)
        rows = self.add(result.hits, query, leg)
        self.cache[key] = [r["ref"] for r in rows if "ref" in r]
        self.trace.append(
            {"query": query.query_text, "mode": result.retrieval_mode, "refs": self.cache[key]}
        )
        return {"matches": rows, "mode": result.retrieval_mode}

    def read(self, ref: str):
        source = self.refs.get(ref)
        if not source or not source.query:
            raise ValueError("Chỉ mở được mã đoạn đã tra cứu trong kho.")
        return {
            "neighbours": self.add(
                self.library.neighbours(source.chunk_id), source.query, source.leg
            )
        }

    def online(self, query: str):
        if not self.web:
            raise ValueError("Chưa bật tra cứu web.")
        rows = []
        if any(t["mode"] == "web" for t in self.trace):
            raise ValueError("Đã dùng lượt tìm web của câu hỏi này.")
        event = {"query": query, "mode": "web", "refs": []}
        self.trace.append(event)
        for hit in self.web.search(query):
            if len(self.refs) >= 40 or len(hit.excerpt) > self.remaining:
                break
            self.remaining -= len(hit.excerpt)
            ref = f"S{len(self.refs) + 1}"
            self.refs[ref] = Citation(hit.title, "Trích đoạn tìm kiếm web", hit.url, True)
            rows.append({"ref": ref, "title": hit.title, "text": hit.excerpt, "advisory": True})
        event["refs"] = [r["ref"] for r in rows]
        return {"matches": rows}
