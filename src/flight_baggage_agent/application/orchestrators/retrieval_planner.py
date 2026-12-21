"""Plan focused evidence searches without I/O or policy decisions."""

from dataclasses import dataclass

from flight_baggage_agent.application.orchestrators.input_normalizer import (
    InputNormalizer,
)
from flight_baggage_agent.application.ports.language_model import InvalidExtraction
from flight_baggage_agent.application.queries.generated_queries import (
    QueryDraft,
    searchable,
    validate_drafts,
)
from flight_baggage_agent.application.queries.retrieval_terms import Topic, item_terms
from flight_baggage_agent.domain.models.input import AgentInput, NormalizedInput
from flight_baggage_agent.domain.models.intent import BaggageType, ItemLocation
from flight_baggage_agent.domain.models.item import Item
from flight_baggage_agent.domain.models.retrieval import (
    DocumentCategory,
    EvidenceNeed,
    RetrievalPlan,
    SearchQuery,
)
from flight_baggage_agent.domain.models.trip import FlightSegment, Trip


class PlanningError(ValueError):
    """The caller must clarify the scope or subject before searching."""


_GENERAL = ("national_law_security", "international_regulation")
_POLICY = ("airline_policy",)
_LOCAL = ("airport_customs", "national_law_security")
_CARRIERS = {"VN": "Vietnam Airlines", "VJ": "Vietjet Air"}
_SCOPE = {
    BaggageType.CABIN: ("hành lý xách tay", "carry-on baggage"),
    BaggageType.CHECKED: ("hành lý ký gửi", "checked baggage"),
}


def _airline_hint(trip: Trip, operator: str | None) -> str:
    if operator:
        return _CARRIERS.get(operator, operator)
    # A mention in free text is a search hint, never an operating-carrier filter.
    name = (trip.mentioned_carrier or "").casefold()
    if name in ("vietjet air", "vietjet", "vj"):
        return _CARRIERS["VJ"]
    if name in ("vietnam airlines", "vna", "vn"):
        return _CARRIERS["VN"]
    return ""


@dataclass
class _LegSearches:
    """Accumulate searches for one leg, with IDs unique across the itinerary."""

    needs: list[EvidenceNeed]
    kind: BaggageType
    top_k: int
    trip: Trip
    leg: FlightSegment | None

    @property
    def operator(self) -> str | None:
        return self.leg.operating_carrier if self.leg else None

    def add(
        self,
        topic: Topic,
        subject: str,
        *,
        item_id: str | None = None,
        baggage_id: str | None = None,
        categories: tuple[DocumentCategory, ...] | None = None,
        destination: str | None = None,
    ) -> None:
        leg = self.leg
        origin = leg.origin.country if leg and leg.origin else None
        arrival = leg.destination.country if leg and leg.destination else None
        route = {"domestic": "nội địa", "international": "quốc tế"}.get(self.trip.route_type, "")
        if origin and arrival:
            route = "nội địa" if origin == arrival else "quốc tế"
        vi, en = _SCOPE[self.kind]
        text = " ".join(filter(None, (subject, topic.vi, vi, route, topic.en, en)))
        self.append(
            topic.purpose,
            (text,),
            item_id=item_id,
            baggage_id=baggage_id,
            categories=categories,
            destination=destination,
        )

    def append(
        self,
        purpose: str,
        texts: tuple[str, ...],
        *,
        item_id: str | None = None,
        baggage_id: str | None = None,
        categories: tuple[DocumentCategory, ...] | None = None,
        destination: str | None = None,
        broader: str | None = None,
    ) -> None:
        leg = self.leg
        origin = leg.origin.country if leg and leg.origin else None
        index = len(self.needs) + 1
        if categories is None:
            categories = _GENERAL + _POLICY if self.operator else _GENERAL

        def query(text: str, suffix: str) -> SearchQuery:
            return SearchQuery(
                query_id=f"query-{index}{suffix}",
                query_text=text,
                baggage_type=self.kind,
                carrier=self.operator if "airline_policy" in categories else None,
                country=destination or origin,
                flight_date=leg.departure_date if leg else None,
                doc_categories=categories,
                top_k=self.top_k,
            )

        self.needs.append(
            EvidenceNeed(
                need_id=f"need-{index}",
                purpose=purpose,
                item_id=item_id,
                baggage_id=baggage_id,
                segment_id=leg.segment_id if leg else None,
                queries=tuple(
                    query(text, f"-{i}" if len(texts) > 1 else "")
                    for i, text in enumerate(texts, 1)
                ),
                broader_query=query(broader, "-broader") if broader else None,
            )
        )

    def generated(self, draft: QueryDraft, *, transfer: bool, destination: str | None) -> None:
        purpose = draft.purpose
        if (purpose == "transit" and not transfer) or (purpose == "import" and not destination):
            return
        categories = None
        if purpose in {"airline_policy", "allowance", "piece_limits", "infant"}:
            categories = _POLICY
        elif purpose in {"import", "transit"}:
            categories = _LOCAL
        self.append(
            purpose,
            (draft.vi, draft.en),
            item_id=draft.item_id,
            baggage_id=draft.baggage_id,
            categories=categories,
            destination=destination if purpose == "import" else None,
            broader=draft.broader,
        )

    def unscoped_policies(self, drafts: tuple[QueryDraft, ...]) -> None:
        # Without an operator, the general search excludes airline documents.
        # Reuse one model-written pair under the isolated policy filter if omitted.
        covered = {d.item_id for d in drafts if d.purpose == "airline_policy"}
        for draft in drafts:
            if (
                not draft.item_id
                or draft.item_id in covered
                or draft.purpose in {"transit", "import"}
            ):
                continue
            covered.add(draft.item_id)
            self.append(
                "airline_policy", (draft.vi, draft.en), item_id=draft.item_id, categories=_POLICY
            )

    def item(self, item: Item, *, with_infant: bool, import_country: str | None) -> None:
        subject, topics = item_terms(item, with_infant=with_infant)
        if subject:
            carriage = Topic("carriage", "điều kiện vận chuyển", "restrictions")
            self.add(carriage, subject, item_id=item.item_id)
        for topic in topics:
            self.add(topic, subject, item_id=item.item_id)
        if not subject:
            return
        # Keep potential airline policies isolated from general evidence when
        # the operating carrier is unknown. A match cannot establish the carrier.
        airline = _airline_hint(self.trip, self.operator)
        policy = Topic("airline_policy", airline or "điều lệ vận chuyển", "conditions of carriage")
        self.add(policy, subject, item_id=item.item_id, categories=_POLICY)
        if import_country:
            customs = Topic("import", "nhập cảnh kiểm dịch hải quan", "import customs quarantine")
            self.add(
                customs,
                subject,
                item_id=item.item_id,
                categories=_LOCAL,
                destination=import_country,
            )

    def baggage(self, context: NormalizedInput, *, with_infant: bool) -> None:
        airline = _airline_hint(self.trip, self.operator)
        fields = (airline, self.leg.cabin_class, self.leg.fare_family) if self.leg else (airline,)
        fare = " ".join(filter(None, fields))
        allowance = Topic(
            "allowance", "hạn mức miễn cước số kiện tổng trọng lượng", "baggage allowance"
        )
        self.add(allowance, fare, categories=_POLICY)
        pieces = context.baggage.pieces if context.baggage else ()
        for piece in pieces or (None,):
            personal = piece and piece.personal_item
            limits = Topic(
                "piece_limits",
                "kích thước khối lượng tối đa mỗi kiện",
                "personal item" if personal else "weight dimensions per piece",
            )
            self.add(
                limits, fare, categories=_POLICY, baggage_id=piece.baggage_id if piece else None
            )
        if with_infant:
            infant = Topic("infant", "quyền lợi hành lý trẻ sơ sinh", "infant allowance")
            self.add(infant, fare, categories=_POLICY)


def _import_country(trip: Trip) -> str | None:
    if not trip.segments:
        return None
    first, last = trip.segments[0].origin, trip.segments[-1].destination
    if not last or not last.country:
        return None
    if first and first.country:
        return last.country if first.country != last.country else None
    # An explicit destination alone is enough to look for potential customs
    # restrictions. The rule stage still has to establish border crossing.
    return None if trip.route_type == "domestic" else last.country


@dataclass(frozen=True)
class RetrievalPlanner:
    """One independent search group per item, issue and flight segment."""

    top_k: int = 5

    def plan_turn(self, request: AgentInput, normalizer: InputNormalizer) -> RetrievalPlan:
        """Primary path for text. Never retry or substitute template queries on errors."""
        context, drafts = normalizer.normalize_with_queries(request)
        return self.plan(context, drafts=drafts)

    def plan(
        self, context: NormalizedInput, *, drafts: tuple[QueryDraft, ...] | None = None
    ) -> RetrievalPlan:
        """Drafts from the model, or the offline baseline for existing normalized fixtures."""
        intent = context.intent
        if intent is None:
            raise PlanningError("Chưa xác định hành lý xách tay hay ký gửi.")
        trip = context.effective_trip or Trip()
        passenger = context.passenger or context.original_input.passenger
        with_infant = bool(passenger and passenger.accompanied_infant.value)
        legs = trip.segments or (None,)
        needs: list[EvidenceNeed] = []
        for item in context.items:
            if item.location is not None and (item.location == ItemLocation.CHECKED) != (
                intent.baggage_type == BaggageType.CHECKED
            ):
                raise PlanningError(f"Vị trí của {item.item_id} khác loại hành lý cần kiểm tra.")
        if drafts is not None:
            if not intent.whole_baggage and not any(searchable(i) for i in context.items):
                raise PlanningError("Chưa xác định được vật cần tra cứu.")
            drafts = validate_drafts(context, drafts, has_import=bool(_import_country(trip)))
        for position, leg in enumerate(legs):
            searches = _LegSearches(needs, intent.baggage_type, self.top_k, trip, leg)
            destination = _import_country(trip) if position == len(legs) - 1 else None
            if drafts is not None:
                for draft in drafts:
                    searches.generated(draft, transfer=position > 0, destination=destination)
                if not searches.operator:
                    searches.unscoped_policies(drafts)
                continue
            for item in context.items:
                searches.item(item, with_infant=with_infant, import_country=destination)
            if position and leg:
                has_liquid = any(
                    n.segment_id == leg.segment_id and n.purpose == "volume" for n in needs
                )
                transit = Topic("transit", "soi chiếu nối chuyến", "transfer screening")
                if has_liquid and intent.baggage_type == BaggageType.CABIN:
                    transit = Topic(
                        "transit",
                        "soi chiếu nối chuyến chất lỏng túi niêm phong",
                        "transfer screening duty-free liquids STEB",
                    )
                airport = leg.origin.airport if leg.origin else None
                searches.add(transit, airport or "", categories=_LOCAL)
            if intent.whole_baggage:
                searches.baggage(context, with_infant=with_infant)
        if not intent.whole_baggage and not any(n.item_id for n in needs):
            raise PlanningError("Chưa xác định được vật cần tra cứu.")
        if not needs:
            raise InvalidExtraction("Mô hình không tạo truy vấn có thể thực thi.")
        return RetrievalPlan(normalized_input=context, needs=tuple(needs))
