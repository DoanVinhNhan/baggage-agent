"""Expose only in-scope passages, with stable handles for one conversation."""

import json
import re
from dataclasses import dataclass, field, replace
from datetime import date
from unicodedata import normalize

from flight_baggage_agent.application.ports.agent import Library, WebSearch
from flight_baggage_agent.application.ports.retriever import ResearchBatch, SearchOptions
from flight_baggage_agent.application.queries.fusion import combine, passage_key
from flight_baggage_agent.application.queries.agent_tools import Outline, Query, Read, Research, Summary
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.retrieval import SearchQuery
from flight_baggage_agent.domain.models.trip import FlightSegment, Trip

SCOPES = {
    "airline": ("airline_policy",),
    "regulation": ("international_regulation", "national_law_security"),
    "customs": ("airport_customs", "national_law_security"),
}

PRIVATE = re.compile(
    r"(?i)\b(?:api[_ ]?key|bearer)\b\s*[:=]?\s*[\w.-]+|[\w.+-]+@[\w.-]+|(?:\+?\d[ .-]?){9,}|AIza[\w-]{20,}|sk-or-v1-[\w-]+"
)
# Match a labelled identifier, not the first word of a description of a booking.
IDENTIFIER = re.compile(
    r"(?i)\b(?P<label>pnr|mã đặt chỗ|booking (?:code|reference)|hộ chiếu|passport)\b"
    r"(?P<separator>(?:\s+(?:vietjet(?: air)?|vietnam airlines|bamboo(?: airways)?))?"
    r"(?:\s+của (?:tôi|mình|em))?(?:\s+(?:là|số|is|no\.?))?\s*[:=#]?\s*)"
    r"(?P<value>[a-z0-9]+(?:-[a-z0-9]+)*)\b",
)


def _mask_identifier(match: re.Match) -> str:
    value = match["value"]
    booking = match["label"].lower() not in {"hộ chiếu", "passport"}
    has_digits = len(value) >= 4 and any(c.isdigit() for c in value)
    letters = booking and value.lower() not in {"bamboo", "vietjet", "vietnam"} and (
        len(value) == 6 or (value.isupper() and 5 <= len(value) <= 8)
    )
    if has_digits or letters:
        return match["label"] + match["separator"] + "…"
    return match[0]


def redact(text: str) -> str:
    return PRIVATE.sub("…", IDENTIFIER.sub(_mask_identifier, text))


def _compact_passage(row: dict) -> dict:
    if "chunk_id" not in row:
        return row
    source = " · ".join(dict.fromkeys(row[k] for k in ("title", "publisher", "version", "locator")))
    baggage = {"cabin": "xách tay", "checked": "ký gửi", "both": "xách tay và ký gửi"}
    scope = [baggage.get(row["baggage_scope"], row["baggage_scope"])]
    for key, label in (
        ("carriers", "hãng"), ("countries", "nước"), ("airports", "sân bay"),
        ("route_types", "chặng"),
    ):
        if row.get(key):
            scope.append(f"{label} {', '.join(row[key])}")
    if row.get("effective_from"):
        scope.append(f"từ {row['effective_from']}")
    if row.get("effective_to"):
        scope.append(f"đến {row['effective_to']}")
    optional = ("advisory", "review_overdue", "section_title", "section_ref", "pages_ref", "segment_id")
    return {
        "ref": row["ref"],
        "source": source,
        "scope": " · ".join(scope),
        "text": row["text"],
        "verification_status": row["verification_status"],
        **{k: row[k] for k in optional if row.get(k)},
    }


def compact_result(result: dict) -> dict:
    """Project passages for the model only. Keep the full rows for traces and citations."""
    visible = result.copy()
    for field in ("matches", "neighbours", "passages"):
        if field in result:
            visible[field] = [_compact_passage(row) for row in result[field]]
    return visible


def _repeat_notice(count: int) -> str:
    return f"Tìm thấy {count} kết quả. Không có nội dung mới."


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
    source_id: str = ""
    section_id: str = ""
    section_title: str = ""
    # Rank during follow-up only. Cited passages precede explicit reads and search hits.
    cited: bool = False
    opened: bool = False


def applicable(e: Evidence, q: SearchQuery, leg: FlightSegment | None, trip: Trip) -> bool:
    if (
        not e.public_for_llm
        or e.authority_tier == 5
        or e.verification_status == "synthetic_test_fixture"
        or e.effective_status != "active"
        or not q.accepts_baggage(e.baggage_scope)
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


@dataclass(frozen=True)
class SourceMemory:
    """Session-local identifiers and locators only. Never persist tool responses."""

    ids: dict[tuple[str, str, str], str] = field(default_factory=dict)
    serial: int = 0
    link_serial: int = 0
    turns: tuple[dict[str, Citation], ...] = ()
    links: dict[str, Outline | Read] = field(default_factory=dict)
    trip: Trip = field(default_factory=Trip)


_CARRIER_NAMES = {"VN": r"Vietnam Airlines", "VJ": r"Vietjet(?: Air)?"}
_SUBSCRIPTS = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")


def _focus(question: str, scope: SearchQuery) -> str:
    """Keep amounts and negation. Only simplify a carrier or date already used as a filter."""
    text = " ".join(normalize("NFC", question).translate(_SUBSCRIPTS).split())
    name = _CARRIER_NAMES.get(scope.carrier)
    if name and not any(
        re.search(rf"\b{other}\b", text, re.I)
        for code, other in _CARRIER_NAMES.items() if code != scope.carrier
    ):
        # Keep the subject in questions such as "Vietjet có hỗ trợ ...?".
        text = re.sub(rf"\b(máy bay|ký gửi|hãng) {name}\b", r"\1", text, flags=re.I)
        text = re.sub(rf"\b(?:trên|của|khi bay)\s+{name}\b", "", text, flags=re.I)
        text = re.sub(rf"^{name}\b", "Hãng", text, flags=re.I)
        text = re.sub(rf"\b{name}\b", "hãng", text, flags=re.I)
    if day := scope.flight_date:
        date_text = rf"(?:{day.isoformat()}|0?{day.day}/0?{day.month}/{day.year})"
        # Preserve comparisons, purchase dates and effective dates.
        if len(re.findall(r"\d{4}-\d\d-\d\d|\d{1,2}/\d{1,2}/\d{4}", text)) == 1:
            text = re.sub(rf"\b(bay) (?:vào )?ngày {date_text}\b", r"\1", text, flags=re.I)
    text = re.sub(r"\s+([?.!,])", r"\1", " ".join(text.split()))
    if not any(c.isalnum() for c in text):
        return question
    if redact(text) != text:
        raise ValueError("Không đưa thông tin định danh vào câu hỏi.")
    return text


class Sources:
    def __init__(
        self, library: Library, trip: Trip, k: int, web: WebSearch | None, *,
        document_context: bool = True, memory: SourceMemory | None = None,
        question: str = "", options: SearchOptions = SearchOptions(),
    ):
        self.document_context = document_context
        self.summarized: set[str] = set()
        self.outlines: dict[str, list[dict]] = {}
        self.shown_sections: set[tuple[str, str, SearchQuery | None, str | None]] = set()
        self.library = library
        self.trip = trip
        self.k = k
        self.web = web
        # Stage changes locally. A failed answer must leave the session untouched.
        self.memory = memory or SourceMemory()
        self.ids = self.memory.ids.copy()
        self.serial = self.memory.serial
        self.link_serial = self.memory.link_serial
        self.used: dict[str, None] = {}
        self.opened: dict[str, None] = {}
        self.refs: dict[str, Citation] = {}
        # Only passages actually delivered in this chat count as already shown.
        self.chunk_refs: dict[tuple[str, str, str], str] = {}
        self.recalled: list[dict] = []
        self.archived: dict[str, Citation] = {}
        self.links: dict[str, Outline | Read] = {}
        self.cache = {}
        self.options = options
        # Do not send URLs, identifiers, attached context, or old messages to the encoder.
        self.original = re.sub(r"(?i)(?:https?://|www\.)\S+", "…", redact(question)).strip()
        self.original_key = None
        self.sent_hints = set()
        self.batch_refs = {}
        self.remaining = 60000
        self.trace = []

    def _new_ref(self) -> str:
        self.serial += 1
        return f"S{self.serial}"

    def snapshot(self, cited: dict[str, Citation]) -> SourceMemory:
        # Replaying a passage alone does not extend its life in the conversation.
        active = {
            ref: replace(self.refs[ref], cited=ref in cited, opened=ref in self.opened)
            for ref in dict.fromkeys((*cited, *self.opened, *self.used))
            if ref in self.refs and self.refs[ref].chunk_id
        }
        turns = (*self.memory.turns, active)[-5:]
        retained = {ref for turn in turns for ref in turn}
        return SourceMemory(
            ids=self.ids, serial=self.serial, link_serial=self.link_serial, turns=turns,
            links={key: link for key, link in self.links.items() if link.ref in retained},
            trip=self.trip,
        )

    def restore(self) -> list[dict]:
        """Reopen original passages by ID in the current catalog, without a search."""
        # A changed itinerary invalidates the old selection and its navigation.
        # Stable S identifiers remain available if a fresh lookup finds the same source.
        if self.memory.trip != self.trip:
            self.memory = SourceMemory()
            return []
        # Stable sort keeps the newest occurrence within each priority class.
        previous = [item for turn in reversed(self.memory.turns) for item in turn.items()]
        previous.sort(key=lambda pair: (pair[1].cited, pair[1].opened), reverse=True)
        rows = []
        seen = set()
        for ref, old in previous:
            if ref in seen or not old.query:
                continue
            seen.add(ref)
            try:
                hits = self.library.read_document(
                    old.chunk_id, section_id=None, page_radius=None, chunk_radius=0
                )
            except (KeyError, ValueError):
                continue
            for e in hits:
                key = (e.source_id, e.version, e.chunk_id)
                if self.ids.get(key) != ref or not applicable(e, old.query, old.leg, self.trip):
                    continue
                self.archived[ref] = old
                # Leave some room at the start. New evidence can reclaim more later.
                if len(rows) < 32 and len(e.excerpt) <= self.remaining - 15000:
                    row, = self.add((e,), old.query, old.leg)
                    if old.leg:
                        row["segment_id"] = old.leg.segment_id
                    rows.append(row)
                break
        self.used.clear()
        self.links = {
            key: link for key, link in self.memory.links.items()
            if link.ref in self.refs or link.ref in self.archived
        }
        for row in rows:
            self._navigation(row)
        self.recalled = rows
        return rows

    def _make_room(self, size: int, *, slots: int = 1) -> bool:
        """Only evict replayed material. Never remove a passage used in this turn."""
        free = self.remaining
        victims = []
        for row in reversed(self.recalled):
            if len(self.refs) + slots - len(victims) <= 40 and size <= free:
                break
            ref = row["ref"]
            if ref in self.used or ref in self.opened or self.refs[ref].cited:
                continue
            victims.append(row)
            free += len(row["text"])
        if len(self.refs) + slots - len(victims) > 40 or size > free:
            return False
        for row in victims:
            ref = row["ref"]
            old = self.archived[ref] = self.refs.pop(ref)
            del self.chunk_refs[old.source_id, old.version, old.chunk_id]
            self.recalled.remove(row)
        self.remaining = free
        return True

    def _navigation(self, row):
        ref = row["ref"]
        source = self.refs[ref]
        if source.section_id:
            row["section_title"] = source.section_title
            row["section_ref"] = self._link(Read(ref=ref, section_id=source.section_id))
        row["pages_ref"] = self._link(Read(ref=ref, page_radius=1))

    def _link(self, target: Outline | Read) -> str:
        # Only self.refs can be cited.
        for ref, existing in self.links.items():
            if existing == target:
                return ref
        self.link_serial += 1
        ref = f"R{self.link_serial}"
        self.links[ref] = target
        return ref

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
                or (q.baggage_type is None and e.baggage_scope != "both")
                or bool(e.carriers and (not leg or not leg.operating_carrier))
                or bool(e.countries and "INTL" not in e.countries and not q.country)
                or bool(e.airports and not airport)
                or bool(e.route_types and len(e.route_types) < 3 and not route)
            )
            key = (e.source_id, e.version, e.chunk_id)
            if ref := self.chunk_refs.get(key):
                # Keep the original navigation scope and never downgrade a warning.
                self.used[ref] = None
                row = {"ref": ref, "already_shown": True}
                if advisory and not self.refs[ref].advisory:
                    self.refs[ref] = replace(self.refs[ref], advisory=True)
                    row["advisory"] = True
                rows.append(row)
                continue
            if not self._make_room(len(e.excerpt)):
                rows.append({"skipped": "Giới hạn ngữ cảnh."})
                continue
            self.remaining -= len(e.excerpt)
            if key not in self.ids:
                self.ids[key] = self._new_ref()
            ref = self.ids[key]
            self.used[ref] = None
            self.chunk_refs[key] = ref
            old = self.archived.pop(ref, None)
            if old and old.advisory:
                advisory = True
            scope = q.model_copy(update={"query_text": "context", "level": "chunk"})
            self.refs[ref] = Citation(
                e.title,
                e.locator,
                str(e.url or ""),
                advisory,
                e.chunk_id,
                scope,
                leg,
                e.version,
                e.source_id,
                section_id=old.section_id if old else "",
                section_title=old.section_title if old else "",
                cited=bool(old and old.cited),
                opened=bool(old and old.opened),
            )
            rows.append(
                {
                    "ref": ref,
                    "advisory": advisory,
                    "chunk_id": e.chunk_id,
                    "text": e.excerpt,
                    **e.model_dump(
                        mode="json",
                        include={
                            "source_id",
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

    def search(self, request: Query, *, visible: set[str] | None = None):
        leg = segment(self.trip, request.segment_id)
        point = (leg.destination if request.scope == "customs" else leg.origin) if leg else None

        def resolve(fixed, proposed):
            if fixed and proposed and fixed != proposed:
                raise ValueError("Bộ lọc mâu thuẫn với chặng bay.")
            return fixed or proposed

        template = SearchQuery(
            query_id="agent",
            level=request.level,
            query_text=request.queries[0],
            reliable_aliases_only=isinstance(request, Research),
            baggage_type=request.baggage_type,
            carrier=resolve(leg and leg.operating_carrier, request.carrier),
            country=resolve(point and point.country, request.country),
            flight_date=resolve(leg and leg.departure_date, request.flight_date),
            top_k=self.k,
            **({"doc_categories": SCOPES[request.scope]} if request.scope in SCOPES else {}),
        )
        queries = {}
        for term in request.queries:
            text = _focus(term, template) if isinstance(request, Research) else term
            queries[term] = template.model_copy(update={"query_text": text})
        if self.options.original or self.options.semantic:
            return self._research(queries, request, template, leg, visible)
        skipped_queries = []
        matches = {}
        by_query = {}
        modes = set()
        skipped = False
        for term, query in queries.items():
            cache_query = query
            if isinstance(request, Research):
                canonical = query.query_text.rstrip("?.! ").casefold() or query.query_text
                cache_query = query.model_copy(update={"query_text": canonical})
            key = (cache_query, request.segment_id)
            if key not in self.cache:
                if len(self.cache) >= 8:
                    skipped_queries.append(term)
                    continue
                rows, mode = self._lookup(query, leg, key)
                modes.add(mode)
                for row in rows:
                    if "ref" in row:
                        matches.setdefault(row["ref"], row)
                    else:
                        skipped = True
            by_query[term] = self.cache[key]

        mapping = {"by_query": by_query} if len(queries) > 1 else {}
        if skipped_queries:
            mapping["skipped_queries"] = skipped_queries
            mapping["notice"] = "Đã dùng hết 8 truy vấn mới cho câu hỏi này."
        if not by_query:
            return {"matches": [], **mapping}
        refs = list(dict.fromkeys(ref for group in by_query.values() for ref in group))
        rows = list(matches.values())
        if skipped:
            rows.append({"skipped": "Giới hạn ngữ cảnh."})
        # Cached queries contribute refs but no rows. Keep budget warnings intact.
        if refs and not skipped_queries and all(row.get("already_shown") for row in rows):
            mapping["notice"] = _repeat_notice(len(refs))
        if not modes:
            return {"repeated": True, "refs": refs, **mapping}
        result = {"matches": rows, "mode": modes.pop() if len(modes) == 1 else "mixed", **mapping}
        if self.document_context:
            self._add_context(result)
        return result

    def _research(self, queries, request, template, leg, visible):
        """Plan one batched lookup per tool call. The original is free and scoped once."""
        def cache_key(query):
            text = " ".join(normalize("NFC", query.query_text).casefold().split()).rstrip("?.! ")
            return (template.model_copy(update={"query_text": text}), request.segment_id)

        pending, keys, skipped = {}, {}, []
        origin = self.original_key
        if self.options.original and origin is None and any(c.isalnum() for c in self.original):
            original = template.model_copy(update={"query_text": self.original, "query_id": "user"})
            origin = cache_key(original)
            pending[origin] = original

        for term, query in queries.items():
            key = cache_key(query)
            if key not in self.cache and key not in pending:
                if len(self.cache) + len(pending) >= 8 + int(origin is not None):
                    skipped.append(term)
                    continue
                pending[key] = query
            keys[term] = key

        extra = {}
        if skipped:
            extra.update(skipped_queries=skipped, notice="Đã dùng hết 8 truy vấn mới cho câu hỏi này.")
        if not keys and not pending:
            return {"matches": [], **extra}
        matches = []
        batch_key = frozenset(keys.values())
        if pending:
            batch = (
                self.library.search_many(list(pending.values()), self.options)
                if self.options.semantic else
                ResearchBatch(results=tuple((q, self.library.search(q)) for q in pending.values()))
            )
            # Another branch may have seen the best hit. Only de-prioritise
            # passages in the transcript of the branch that is actually asking.
            shown = self.chunk_refs if visible is None else {
                key for key, ref in self.chunk_refs.items() if ref in visible
            }
            for query, result, hit in combine(
                batch.results, lambda e, q: applicable(e, q, leg, self.trip), shown, self.k
            ):
                matches.extend(self._passages((hit,), query, leg, result))
            self.original_key = origin
            for query, result in batch.results:
                refs = list(dict.fromkeys(
                    self.chunk_refs[passage_key(hit)] for hit in result.hits
                    if passage_key(hit) in self.chunk_refs and applicable(hit, query, leg, self.trip)
                ))
                if not query.query_id.startswith("expanded/"):
                    self.cache[cache_key(query)] = refs
                self._record(query, result, refs, batch.semantic_mode)
            # Keep the actual reference set of each query. Shared references
            # from the expansion belong to this batch, not to a different intent.
            if len(keys) > 1:
                extra["by_query"] = {term: self.cache[key] for term, key in keys.items()}
            self.batch_refs[batch_key] = [row["ref"] for row in matches if "ref" in row]
            if self.options.suggestions:
                hints = {"navigation_only": True}
                for name, values in (("concepts", batch.concepts), ("questions", batch.questions)):
                    for item in values:
                        if item not in self.sent_hints and len(item) <= self.remaining:
                            hints.setdefault(name, []).append(item)
                            self.sent_hints.add(item)
                            self.remaining -= len(item)
                if len(hints) > 1:
                    extra["research_hints"] = hints
        refs = list(dict.fromkeys([
            *self.batch_refs.get(batch_key, []),
            *(ref for k in keys.values() for ref in self.cache[k]),
        ]))
        if refs and not skipped and all(row.get("already_shown") for row in matches):
            extra["notice"] = _repeat_notice(len(refs))
        if not pending:
            return {"repeated": True, "refs": refs, **extra}
        modes = {r.retrieval_mode for _, r in batch.results}
        result = {"matches": matches, "mode": modes.pop() if len(modes) == 1 else "mixed", **extra}
        if self.document_context:
            self._add_context(result)
        return result

    def _lookup(self, query, leg, key):
        result = self.library.search(query)
        rows = self._passages(result.hits, query, leg, result)
        self.cache[key] = [r["ref"] for r in rows if "ref" in r]
        self._record(query, result, self.cache[key])
        return rows, result.retrieval_mode

    def _passages(self, hits, query, leg, result):
        rows = self.add(hits, query, leg)
        for row in rows:
            if "chunk_id" in row:
                meta = result.navigation.get(row["chunk_id"], {})
                ref = row["ref"]
                if meta.get("section_id"):
                    self.refs[ref] = replace(
                        self.refs[ref], section_id=meta["section_id"],
                        section_title=meta.get("section_title", ""),
                    )
                self._navigation(row)
        return rows

    def _record(self, query, result, refs, semantic_mode=""):
        self.trace.append(
            {
                "query": query.query_text,
                "level": query.level,
                "mode": result.retrieval_mode,
                "refs": refs,
                **({"origin": query.query_id} if self.options.original or self.options.semantic else {}),
                **({"semantic_mode": semantic_mode} if semantic_mode else {}),
                "fallback_reason": result.fallback_reason,
                **({
                    "rerank_model": result.rerank_model,
                    "rerank_error": result.rerank_error,
                    "rerank_cost_usd": result.rerank_cost_usd,
                } if result.rerank_model else {}),
            }
        )

    def _add_context(self, result):
        # Add navigation only after allocating the budget for all original passages.
        documents = {}
        for row in result["matches"]:
            if "chunk_id" not in row:
                continue
            source = row["source_id"]
            ref = row["ref"]
            doc = documents.setdefault(source, {"refs": [], "navigation_only": True})
            doc["refs"].append(ref)
            if source not in self.summarized:
                self.summarized.add(source)
                try:
                    summary = self.library.read_summary(row["chunk_id"])["summary"]
                except ValueError:
                    summary = ""
                if summary and len(summary) <= self.remaining:
                    doc["summary"] = summary
                    self.remaining -= len(summary)
            if "section_ref" not in row:
                continue
            if source not in self.outlines:
                try:
                    self.outlines[source] = self.library.read_outline(row["chunk_id"])
                except ValueError:
                    self.outlines[source] = []
            sections = self.outlines[source]
            section = self.links[row["section_ref"]].section_id
            center = next((i for i, s in enumerate(sections) if s["section_id"] == section), None)
            if center is None:
                continue
            citation = self.refs[ref]
            segment_id = citation.leg.segment_id if citation.leg else None
            for entry in sections[max(0, center - 1) : center + 2]:
                key = (source, entry["section_id"], citation.query, segment_id)
                if key in self.shown_sections or len(entry["title"]) > self.remaining:
                    continue
                self.shown_sections.add(key)
                self.remaining -= len(entry["title"])
                doc.setdefault("outline", []).append(
                    {
                        "ref": self._link(Read(ref=ref, section_id=entry["section_id"])),
                        "title": entry["title"],
                    }
                )
        context = [d for d in documents.values() if "summary" in d or "outline" in d]
        if context:
            result["documents"] = context

    def read(self, request: Summary | Outline | Read):
        target = self.links.get(request.ref)
        if target:
            if isinstance(request, Summary):
                request = Summary(ref=target.ref)
            elif isinstance(request, Outline) and isinstance(target, Read):
                request = Outline(ref=target.ref)
            elif type(request) is type(target):
                request = target
            else:
                raise ValueError("Dùng read_outline với mã mục lục này.")
        source = self.refs.get(request.ref) or self.archived.get(request.ref)
        if not source or not source.query or not source.chunk_id:
            raise ValueError("Chỉ mở được mã đoạn đang có trong ngữ cảnh.")
        self.opened[request.ref] = None
        if isinstance(request, (Summary, Outline)):
            result = {"ref": request.ref, "navigation_only": True}
            if isinstance(request, Summary):
                result.update(self.library.read_summary(source.chunk_id))
            else:
                sections = self.library.read_outline(source.chunk_id)
                start = request.offset
                if start is None:
                    current = next((i for i, entry in enumerate(sections) if entry["current"]), 0)
                    start = current // 20 * 20
                if start >= len(sections):
                    raise ValueError("Vị trí mục lục không hợp lệ.")
                end = start + 20
                result["outline"] = [
                    {
                        "ref": self._link(Read(ref=request.ref, section_id=entry["section_id"])),
                        "title": entry["title"],
                        "page_start": entry["page_start"],
                        "page_end": entry["page_end"],
                        "current": entry["current"],
                    }
                    for entry in sections[start:end]
                ]
                if start:
                    result["previous_ref"] = self._link(
                        Outline(ref=request.ref, offset=max(0, start - 20))
                    )
                if end < len(sections):
                    result["next_ref"] = self._link(Outline(ref=request.ref, offset=end))
            size = len(json.dumps(result, ensure_ascii=False))
            if not self._make_room(size, slots=0):
                raise ValueError("Giới hạn ngữ cảnh.")
            self.remaining -= size
            return result

        adjacent = (
            request.section_id is None
            and request.page_radius is None
            and request.chunk_radius is None
        )
        hits = (
            self.library.neighbours(source.chunk_id)
            if adjacent
            else self.library.read_document(
                source.chunk_id,
                section_id=request.section_id,
                page_radius=request.page_radius,
                chunk_radius=request.chunk_radius,
            )
        )
        if adjacent and request.ref in self.archived:
            # neighbours() normally excludes the centre because it was already visible.
            center = self.library.read_document(
                source.chunk_id, section_id=None, page_radius=None, chunk_radius=0
            )
            hits = [*(e for e in center if e.chunk_id == source.chunk_id), *hits]
        passages = [
            e
            for e in hits
            if e.source_id == source.source_id and e.version == source.version
            and applicable(e, source.query, source.leg, self.trip)
        ]
        if request.offset and request.offset >= len(passages):
            raise ValueError("Vị trí đọc không hợp lệ.")
        end = request.offset + 8
        rows = self.add(passages[request.offset : end], source.query, source.leg)
        for row in rows:
            if "chunk_id" in row:
                self.opened[row["ref"]] = None
        result = {"ref": request.ref, "neighbours" if adjacent else "passages": rows}
        if rows and all(row.get("already_shown") for row in rows):
            result["notice"] = _repeat_notice(len({row["ref"] for row in rows}))
        if end < len(passages) and not any("skipped" in r for r in rows):
            result["next_ref"] = self._link(request.model_copy(update={"offset": end}))
        return result

    def online(self, query: str):
        if not self.web:
            raise ValueError("Chưa bật tra cứu web.")
        rows = []
        if any(t["mode"] == "web" for t in self.trace):
            raise ValueError("Đã dùng lượt tìm web của câu hỏi này.")
        event = {"query": query, "mode": "web", "refs": []}
        self.trace.append(event)
        for hit in self.web.search(query):
            if not self._make_room(len(hit.excerpt)):
                break
            self.remaining -= len(hit.excerpt)
            ref = self._new_ref()
            self.refs[ref] = Citation(hit.title, "Trích đoạn tìm kiếm web", hit.url, True)
            rows.append({"ref": ref, "title": hit.title, "text": hit.excerpt, "advisory": True})
        event["refs"] = [r["ref"] for r in rows]
        return {"matches": rows}
