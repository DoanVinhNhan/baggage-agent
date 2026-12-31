"""Expose only in-scope passages, with stable handles for one conversation."""

import re
from dataclasses import dataclass, field, replace
from datetime import date
from unicodedata import normalize

from flight_baggage_agent.application.ports.agent import Library, WebSearch
from flight_baggage_agent.application.ports.retriever import ResearchBatch, SearchOptions, SearchResponse
from flight_baggage_agent.application.queries.fusion import combine, passage_key
from flight_baggage_agent.application.queries.agent_tools import BranchSearch, Query, Read, Research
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


def validate_terms(terms):
    if any(
        redact(term) != term
        or not term.isprintable()
        or any(x in term.lower() for x in ("://", "@", "site:", "www."))
        for term in terms
    ):
        raise ValueError("Không đưa thông tin định danh hoặc URL vào truy vấn.")


# A label is issued only for a delivered original. Bare D/H/C handles are never labels.
CITATION = re.compile(r"\[(D[1-9]\d*, tr\. [1-9]\d*(?:–[1-9]\d*)?|W[1-9]\d*)\]")
REFERENCE_MARK = re.compile(r"\[([DHCSPRW]\d+(?:[^\]\n]*)?)\]")


def page_location(locator):
    # Page numbers are citation metadata. They can never become tool handles.
    match = re.match(r"Trang (\d+)(?:[-–](\d+))?\b", locator)
    if match:
        return {"page_start": int(match[1]), "page_end": int(match[2] or match[1])}
    return None


def deduplicate_summaries(row, known):
    for parent in ("doc", "section"):
        key = parent + "_summary"
        if key not in row:
            continue
        ref = row[parent + "_ref"]
        if ref in known:
            del row[key]
        else:
            known.add(ref)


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
    optional = ("advisory", "review_overdue", "section_title", "section_ref", "doc_ref",
                "pages_ref", "segment_id", "doc_summary", "section_summary",
                "previous", "next", "citation")
    return {
        "ref": row["ref"],
        "source": source,
        "scope": " · ".join(scope),
        "text": row["text"],
        "verification_status": row["verification_status"],
        **{k: row[k] for k in optional if row.get(k)},
    }


def _model_passage(row: dict, compact: bool) -> dict:
    # Enclose scope and original text together. Keep excerpts and citation IDs verbatim.
    if "chunk_id" not in row or "text" not in row:
        return row
    ref = row["ref"]
    return {
        "begin": rf"<\beginchunk{{{ref}}}>",
        **(_compact_passage(row) if compact else row),
        "end": f"</endchunk{{{ref}}}>",
    }


def model_result(result: dict, compact: bool) -> dict:
    """Project passages for the model only. Keep the full rows for traces and citations."""
    visible = result.copy()
    for field in ("matches", "neighbours", "passages"):
        if field in result:
            visible[field] = [_model_passage(row, compact) for row in result[field]]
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
    pages_ref: dict[str, int] | None = None
    doc_ref: str = ""
    chunk_ids: tuple[str, ...] = ()

    @property
    def label(self):
        if not self.pages_ref:
            return self.doc_ref if self.doc_ref.startswith("W") else ""
        first, last = self.pages_ref["page_start"], self.pages_ref["page_end"]
        pages = str(first) if first == last else f"{first}–{last}"
        return f"{self.doc_ref}, tr. {pages}"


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
    """Remember opened originals by their catalog identity, never by search rank."""

    web_serial: int = 0
    turns: tuple[dict[str, Citation], ...] = ()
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


@dataclass(frozen=True)
class Candidate:
    hit: Evidence
    query: SearchQuery
    leg: FlightSegment | None
    result: SearchResponse

    def summary(self, ref):
        e = self.hit
        meta = self.result.navigation.get(e.chunk_id, {})
        section = meta.get("section_title")
        source = " · ".join(dict.fromkeys(s for s in (e.title, section, e.locator) if s))
        return {"ref": ref, "source": source, "summary": meta.get("summary") or section or e.title}


class Sources:
    def __init__(
        self, library: Library, trip: Trip, k: int, web: WebSearch | None, *,
        document_context: bool = True, memory: SourceMemory | None = None,
        question: str = "", options: SearchOptions = SearchOptions(),
    ):
        self.document_context = document_context
        self._metadata = {}
        self.issue_scopes = {}
        self._guide_summaries = {}
        self._doc_summaries = {}
        self._outlines = {}
        self.library = library
        self.trip = trip
        self.k = k
        self.web = web
        # Stage changes locally. A failed answer must leave the session untouched.
        self.memory = memory or SourceMemory()
        self.web_serial = self.memory.web_serial
        self.used: dict[str, None] = {}
        self.opened: dict[str, None] = {}
        self.refs: dict[str, Citation] = {}
        # Only passages actually delivered in this chat count as already shown.
        self.chunk_refs: dict[tuple[str, str, str], str] = {}
        self.recalled: list[dict] = []
        self.archived: dict[str, Citation] = {}
        self.cache = {}
        self.options = options
        self.query_limit = 8
        # Do not send URLs, identifiers, attached context, or old messages to the encoder.
        self.original = re.sub(r"(?i)(?:https?://|www\.)\S+", "…", redact(question)).strip()
        self.original_key = None
        self.sent_hints = set()
        self.batch_refs = {}
        self.candidates: dict[str, Candidate] = {}
        self.guides: dict[str, Citation] = {}  # D/H are never citations.
        self.remaining = 60000
        self.trace = []

    def citations(self, prose):
        """Combine passages at one page address, preserving all supporting chunk IDs."""
        by_label = {}
        for source in self.refs.values():
            label = source.label
            if not label:
                continue
            old = by_label.get(label)
            if old:
                by_label[label] = replace(
                    old, advisory=old.advisory or source.advisory,
                    chunk_ids=old.chunk_ids + (source.chunk_id,),
                )
            else:
                by_label[label] = replace(source, chunk_ids=(source.chunk_id,) if source.chunk_id else ())
        return {label: by_label[label] for label in CITATION.findall(prose) if label in by_label}

    def snapshot(self, cited: dict[str, Citation]) -> SourceMemory:
        # Replaying a passage alone does not extend its life in the conversation.
        cited_refs = {ref for ref, source in self.refs.items() if source.label in cited}
        active = {
            ref: replace(self.refs[ref], cited=ref in cited_refs, opened=ref in self.opened)
            for ref in dict.fromkeys((*self.opened, *self.used, *sorted(cited_refs)))
            if ref in self.refs and self.refs[ref].chunk_id
        }
        turns = (*self.memory.turns, active)[-5:]
        return SourceMemory(
            web_serial=self.web_serial, turns=turns,
            trip=self.trip,
        )

    def restore(self) -> list[dict]:
        """Reopen original passages by ID in the current catalog, without a search."""
        # A changed itinerary invalidates the old selection and its navigation.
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
                    old.chunk_id, section_id=None, chunk_radius=0
                )
            except (KeyError, ValueError):
                continue
            for e in hits:
                if (passage_key(e) != (old.source_id, old.version, old.chunk_id)
                        or self.library.reference("C", e.chunk_id) != ref
                        or self.library.reference("D", e.source_id) != old.doc_ref
                        or page_location(e.locator) != old.pages_ref
                        or not applicable(e, old.query, old.leg, self.trip)):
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
        for row in rows:
            self._navigation(row)
        self.recalled = rows
        return rows

    def _make_room(self, size: int, *, slots: int = 1, check_only: bool = False) -> bool:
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
        if check_only:
            return True
        for row in victims:
            ref = row["ref"]
            old = self.archived[ref] = self.refs.pop(ref)
            del self.chunk_refs[old.source_id, old.version, old.chunk_id]
            self.recalled.remove(row)
        self.remaining = free
        return True

    def _info(self, chunk_id):
        if chunk_id not in self._metadata:
            lookup = getattr(self.library, "chunk_info", None)
            try:
                meta = lookup(chunk_id) if lookup else None
            except ValueError:
                meta = None
            self._metadata[chunk_id] = dict(meta) if isinstance(meta, dict) else {}
        return self._metadata[chunk_id]

    def _doc_summary(self, source):
        key = source.source_id, source.version
        if key not in self._doc_summaries:
            text = self._info(source.chunk_id).get("doc_summary")
            if not text:
                try:
                    text = self.library.read_summary(source.chunk_id).get("summary")
                except ValueError:
                    text = None
            self._doc_summaries[key] = text if isinstance(text, str) else ""
        return self._doc_summaries[key]

    def _outline(self, source):
        key = source.source_id, source.version
        if key not in self._outlines:
            try:
                rows = self.library.read_outline(source.chunk_id)
            except ValueError:
                rows = []
            self._outlines[key] = rows if isinstance(rows, (list, tuple)) else []
        return self._outlines[key]

    def _guide(self, source, section_id="", title="", summary=""):
        ref = (self.library.reference("H", section_id) if section_id
               else self.library.reference("D", source.source_id))
        self.guides.setdefault(ref, replace(source, section_id=section_id, section_title=title))
        if summary:
            self._guide_summaries[ref] = summary
        return ref

    def _parents(self, source):
        meta = self._info(source.chunk_id)
        section_id = meta.get("section_id") or source.section_id
        result = {"doc_ref": self._guide(source)}
        if loc := page_location(source.locator):
            result["pages_ref"] = loc
        if self.document_context and (text := self._doc_summary(source)):
            result["doc_summary"] = text
        if section_id:
            title = meta.get("section_title") or source.section_title
            summary = meta.get("section_summary", "")
            ref = self._guide(source, section_id, title, summary)
            result.update(section_ref=ref, section_title=title)
            if self.document_context and (summary := self._guide_summaries.get(ref)):
                result["section_summary"] = summary
        return result

    def _navigation(self, row):
        source = self.refs[row["ref"]]
        row.update(self._parents(source))
        if source.label:
            row["citation"] = f"[{source.label}]"
        self.attach_neighbours(row, source)

    @staticmethod
    def _anchor(hit, query, leg, meta):
        scope = query.model_copy(update={"query_text": "context", "level": "chunk"})
        return Citation(
            hit.title, hit.locator, str(hit.url or ""), False, hit.chunk_id,
            scope, leg, hit.version, hit.source_id,
            section_id=meta.get("section_id", ""), section_title=meta.get("section_title", ""),
        )

    def describe(self, row):
        """Attach navigation after keep, so the filter never sees unoffered parent handles."""
        ref = row["ref"]
        if ref in self.candidates:
            item = self.candidates[ref]
            meta = item.result.navigation.get(item.hit.chunk_id, {})
            if meta:
                self._info(item.hit.chunk_id).update(meta)
            return {**row, **self._parents(self._anchor(item.hit, item.query, item.leg, meta))}
        if ref in self.guides and ref.startswith("H"):
            source = self.guides[ref]
            return {**row, "doc_ref": self._guide(source), "doc_summary": self._doc_summary(source)}
        return row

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
            ref = self.library.reference("C", e.chunk_id)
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
                pages_ref=page_location(e.locator), doc_ref=self.library.reference("D", e.source_id),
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

    def _prepare(self, request: Query):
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
        for i, term in enumerate(request.queries):
            text = _focus(term, template) if isinstance(request, Research) else term
            updates = {"query_text": text}
            if isinstance(request, BranchSearch) and self.options.thresholds is None:
                # Both questions cast a single agent vote during ranking.
                updates["query_id"] = ("agent/general", "agent/specific")[i]
            queries[term] = template.model_copy(update=updates)
        return leg, template, queries

    def search(self, request: Query, *, visible: set[str] | None = None):
        if self.options.thresholds is not None:
            return self.research_plan({1: request})[1]
        leg, template, queries = self._prepare(request)
        if self.options.original or self.options.semantic:
            return self._research(queries, request, template, leg)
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

    def _research(self, queries, request, template, leg):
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

        # Never spend the last remaining slot on a category at the expense of
        # the concrete question. Repeated searches still use their cached refs.
        if isinstance(request, BranchSearch):
            missing = {cache_key(q) for q in queries.values()} - self.cache.keys() - pending.keys()
            if len(self.cache) + len(pending) + len(missing) > self.query_limit + int(origin is not None):
                return {"matches": [], "skipped_queries": list(queries),
                        "notice": "Không đủ ngân sách tra cứu cho cả hai câu."}
        for term, query in queries.items():
            key = cache_key(query)
            if key not in self.cache and key not in pending:
                if len(self.cache) + len(pending) >= self.query_limit + int(origin is not None):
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
        batch = None
        if pending:
            batch = (
                self.library.search_many(list(pending.values()), self.options)
                if self.options.semantic else
                ResearchBatch(results=tuple((q, self.library.search(q)) for q in pending.values()))
            )
        if batch is not None:
            for query, result, hit in combine(
                batch.results, lambda e, q: applicable(e, q, leg, self.trip), self.chunk_refs, self.k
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
            # For paired single research the model already chose the branches.
            # Semantic expansion may rank passages, but cannot add new paths to the chat.
            if self.options.suggestions and not isinstance(request, BranchSearch):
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

    def research_plan(self, requests: dict[int, Research]) -> dict[int, dict]:
        """Execute one plan. Deduplicate questions within a scope, never across flight legs."""
        pending, owners, prepared, results = {}, {}, {}, {}

        def register(query, issue):
            leg, scope, _ = prepared[issue]
            text = " ".join(normalize("NFC", query.query_text).casefold().split()).rstrip("?.! ")
            key = scope, leg.segment_id if leg else None, text
            actual = pending.setdefault(key, query)
            owners.setdefault(actual, {})[issue] = None

        for i, request in requests.items():
            try:
                validate_terms(request.queries)
                leg, template, queries = self._prepare(request)
            except ValueError as error:
                results[i] = {"error": str(error)}
                continue
            scope = template.model_copy(update={"query_text": "scope"})
            prepared[i] = leg, scope, queries
            self.issue_scopes[i] = (scope, leg)
        if not prepared:
            return results

        if self.options.original and any(c.isalnum() for c in self.original):
            first = next(iter(prepared))
            leg, scope, _ = prepared[first]
            original = scope.model_copy(update={"query_text": self.original, "query_id": "user"})
            for i, (other_leg, other_scope, _) in prepared.items():
                if (other_leg, other_scope) == (leg, scope):
                    register(original, i)
        for i, (_, _, queries) in prepared.items():
            for query in queries.values():
                register(query, i)

        # Multiple legs may share the identical backend request. Check each leg
        # independently below, including its airport and route type.
        batch = self.library.search_many(list(owners), self.options)
        offered = {i: {} for i in prepared}
        for query, result in batch.results:
            if query not in owners:
                continue
            refs = {}
            groups = {}
            for i in owners[query]:
                leg, scope, _ = prepared[i]
                groups.setdefault(leg, []).append(i)
            for leg, issues in groups.items():
                scope = prepared[issues[0]][1]
                for row in self._candidates(result, scope, leg):
                    refs[row["ref"]] = None
                    for i in issues:
                        offered[i][row["ref"]] = row
            self._record(query, result, list(refs), batch.semantic_mode, issues=owners[query])
        for i, rows in offered.items():
            results[i] = {"candidates": list(rows.values()), "available": len(rows)}
        return results

    def _candidate(self, hit, scope, leg, result):
        scope = scope.model_copy(update={"query_text": "context", "level": "chunk"})
        ref = self.library.reference("C", hit.chunk_id)
        self.candidates.setdefault(ref, Candidate(hit, scope, leg, result))
        return self.candidates[ref].summary(ref)

    def _candidates(self, result, scope, leg):
        for hit in result.hits:
            if result.navigation.get(hit.chunk_id, {}).get("match_level", "chunk") != "chunk":
                continue
            if applicable(hit, scope, leg, self.trip):
                yield self._candidate(hit, scope, leg, result)
        for guide in result.guides:
            anchor = guide.anchor
            if not applicable(anchor, scope, leg, self.trip):
                continue
            source = self._anchor(anchor, scope, leg, {})
            ref = self._guide(source, guide.section_id or "", guide.title, guide.summary)
            yield {
                "ref": ref, "source": anchor.title, "navigation_only": True,
                "title": guide.title, "summary": guide.summary or guide.title,
            }

    def _open_chunk(self, ref, scopes):
        if ref in self.archived and ref not in self.candidates:
            source = self.archived[ref]
            hits = self.library.read_document(source.chunk_id, section_id=None, chunk_radius=0)
            for hit in hits:
                if passage_key(hit) == (source.source_id, source.version, source.chunk_id):
                    self._register_summary(hit, source)
        item = self.candidates.get(ref)
        if not item:
            raise ValueError("Chưa nhận được mã đoạn này.")
        query, leg = next(iter(scopes), (item.query, item.leg))
        rows = self._passages((item.hit,), query, leg, item.result)
        if not rows:
            raise ValueError("Đoạn nằm ngoài phạm vi tra cứu.")
        row, = rows
        if "ref" in row:
            self.opened[ref] = None
        return row

    def read(self, request: Read, *, offered=None, scopes=None):
        refs = dict.fromkeys(request.refs)
        if offered is None:
            offered = self.readable()
        if not refs.keys() <= set(offered):
            raise ValueError("Chỉ đọc mã D, H hoặc C đã nhận.")
        result = {}
        for ref in refs:
            contexts = (scopes or {}).get(ref, ())
            if ref.startswith("D"):
                result.setdefault("documents", []).append(self.document(ref))
            elif ref.startswith("H"):
                result.setdefault("sections", []).append(self.section(ref, contexts))
            else:
                row = self._open_chunk(ref, contexts)
                if "ref" in row:
                    result.setdefault("matches", []).append(row)
                else:
                    result.setdefault("skipped_candidates", []).append(ref)
        if self.document_context:
            self._add_context(result)
        return result

    def readable(self):
        return set(self.guides) | set(self.archived) | (self.candidates.keys() - self.refs.keys())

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
                if meta:
                    self._info(row["chunk_id"]).update(meta)
                ref = row["ref"]
                if meta.get("section_id"):
                    self.refs[ref] = replace(
                        self.refs[ref], section_id=meta["section_id"],
                        section_title=meta.get("section_title", ""),
                    )
                self._navigation(row)
        return rows

    def _record(self, query, result, refs, semantic_mode="", *, issues=()):
        self.trace.append(
            {
                "query": query.query_text,
                "level": query.level,
                "mode": result.retrieval_mode,
                "refs": refs,
                **({"issues": list(issues)} if issues else {}),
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
        # One summary per handle within the result, even for batches of chunks.
        known = set()
        for row in result.get("matches", ()):
            deduplicate_summaries(row, known)

    def document(self, ref):
        source = self.guides[ref]
        outline = [
            {"ref": self._guide(source, s["section_id"], s["title"], s.get("summary", "")),
             "title": s["title"]}
            for s in self._outline(source)
        ]
        return {"ref": ref, "title": source.title, "navigation_only": True,
                "summary": self._guide_summaries.get(ref) or self._doc_summary(source),
                "outline": outline}

    def section(self, ref, scopes=()):
        source = self.guides[ref]
        chunks = []
        for hit in self.library.read_document(
            source.chunk_id, section_id=source.section_id, chunk_radius=None
        ):
            if hit.source_id != source.source_id or hit.version != source.version:
                continue
            for query, leg in scopes or ((source.query, source.leg),):
                if applicable(hit, query, leg, self.trip):
                    chunks.append(self._register_summary(hit, replace(source, query=query, leg=leg)))
                    break
        return {"ref": ref, "title": source.section_title, "navigation_only": True,
                "summary": self._guide_summaries.get(ref, source.section_title),
                "doc_ref": self._guide(source), "doc_summary": self._doc_summary(source),
                "chunks": chunks}

    def _register_summary(self, hit, source):
        meta = self._info(hit.chunk_id)
        result = SearchResponse(hits=(hit,), retrieval_mode="navigation", navigation={hit.chunk_id: meta})
        item = self._candidate(hit, source.query, source.leg, result)
        row = {"ref": item["ref"], "summary": item["summary"]}
        if loc := page_location(hit.locator):
            row["pages_ref"] = loc
        return row

    def attach_neighbours(self, row, source, scopes=()):
        # Regenerate for each reader. Never copy another reader's scope or original text.
        row.pop("previous", None)
        row.pop("next", None)
        adjacent = self.library.neighbours(source.chunk_id)
        for side, hit in adjacent.items():
            if side not in ("previous", "next") or hit.chunk_id == source.chunk_id:
                continue
            if hit.source_id != source.source_id or hit.version != source.version:
                continue
            for query, leg in scopes or ((source.query, source.leg),):
                if applicable(hit, query, leg, self.trip):
                    row[side] = self._register_summary(hit, replace(source, query=query, leg=leg))
                    break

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
            self.web_serial += 1
            ref = f"W{self.web_serial}"
            self.refs[ref] = Citation(hit.title, "Trích đoạn tìm kiếm web", hit.url, True, doc_ref=ref)
            rows.append({"ref": ref, "title": hit.title, "text": hit.excerpt,
                         "citation": f"[{ref}]", "advisory": True})
        event["refs"] = [r["ref"] for r in rows]
        return {"matches": rows}
