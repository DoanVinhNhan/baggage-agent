"""Dedicated query-generation model. No conversation history or normalization prompts."""

import json

from pydantic import ValidationError

from flight_baggage_agent.application.ports.language_model import (
    InvalidExtraction,
    LanguageModel,
    ModelError,
)
from flight_baggage_agent.application.queries.generated_queries import (
    QueryDraft,
    QueryOutput,
    searchable,
)
from flight_baggage_agent.application.skills import query_instructions
from flight_baggage_agent.domain.models.attribute import Attribute
from flight_baggage_agent.domain.models.base import DomainModel
from flight_baggage_agent.domain.models.input import NormalizedInput
from flight_baggage_agent.domain.models.intent import BaggageType, ItemLocation
from flight_baggage_agent.domain.models.trip import Trip


class PlanningError(ValueError):
    """The caller must clarify the scope or subject before searching."""


def import_country(trip: Trip) -> str | None:
    if not trip.segments:
        return None
    first, last = trip.segments[0].origin, trip.segments[-1].destination
    if not last or not last.country:
        return None
    if first and first.country:
        return last.country if first.country != last.country else None
    return None if trip.route_type == "domestic" else last.country


def check_scope(context: NormalizedInput) -> None:
    if context.intent is None:
        raise PlanningError("Chưa xác định hành lý xách tay hay ký gửi.")
    for item in context.items:
        if item.location is not None and (item.location == ItemLocation.CHECKED) != (
            context.intent.baggage_type == BaggageType.CHECKED
        ):
            raise PlanningError(f"Vị trí của {item.item_id} khác loại hành lý cần kiểm tra.")


def require_ready(context: NormalizedInput) -> None:
    """Reject unresolved or contradictory inputs before spending a second request."""
    check_scope(context)
    if context.unresolved_mentions:
        raise PlanningError("Cần làm rõ thông tin còn mơ hồ trước khi viết truy vấn.")
    if not context.items and not context.intent.whole_baggage:
        raise PlanningError("Chưa xác định được vật cần tra cứu.")
    for item in context.items:
        if not searchable(item) or any(c.needs_confirmation for c in item.classifications):
            raise PlanningError("Cần xác nhận tên hoặc nhóm vật trước khi viết truy vấn.")


def known_facts(record: DomainModel) -> dict:
    """Keep only known values. Measurement field names already include their units."""
    facts = {}
    for name in type(record).model_fields:
        attr = getattr(record, name)
        if isinstance(attr, Attribute) and attr.value is not None:
            facts[name] = attr.value
        elif isinstance(attr, DomainModel) and not isinstance(attr, Attribute):
            nested = known_facts(attr)
            if nested:
                facts[name] = nested
    return facts


def baggage_facts(context: NormalizedInput) -> dict:
    """Share only normalized values with the query and answer models."""
    require_ready(context)
    trip = context.effective_trip or Trip()
    passenger = context.passenger or context.original_input.passenger
    items = [
        {
            **item.model_dump(
                include={"item_id", "normalized_name", "location"}, exclude_none=True
            ),
            "classifications": [
                c.model_dump(include={"category_id", "subtype_id"}, exclude_none=True)
                for c in item.classifications
            ],
            **known_facts(item),
        }
        for item in context.items
    ]
    message = {
        "intent": context.intent,
        "baggage_type": context.intent.baggage_type,
        "items": items,
        "has_transfer": len(trip.segments) > 1,
        "check_import": import_country(trip) is not None,
    }
    if passenger and passenger.accompanied_infant.value is not None:
        message["with_infant"] = passenger.accompanied_infant.value
    if context.intent.whole_baggage and context.baggage:
        message["baggage"] = {
            **known_facts(context.baggage),
            "pieces": [
                {
                    **piece.model_dump(
                        include={"baggage_id", "personal_item", "item_ids"}, exclude_none=True
                    ),
                    **known_facts(piece),
                }
                for piece in context.baggage.pieces
            ],
        }
    return message


def query_message(context: NormalizedInput) -> str:
    return json.dumps(
        baggage_facts(context), ensure_ascii=False, default=str, separators=(",", ":")
    )


def query_schema() -> dict:
    """Keep Gemini's decoding grammar small. QueryOutput enforces the full limits."""
    # A bounded list can replicate the whole item grammar at every position.
    # Inline this single, non-recursive object and omit optional strings when absent.
    draft = QueryDraft.model_json_schema()
    fields = draft["properties"]
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["search_needs"],
        "properties": {
            "search_needs": {
                "type": "array",
                "description": "Từ 1 đến 48 cặp truy vấn. Bỏ qua các trường tùy chọn khi không dùng.",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": draft["required"],
                    "properties": {
                        name: {
                            "type": "string",
                            **({"enum": field["enum"]} if "enum" in field else {}),
                        }
                        for name, field in fields.items()
                    },
                },
            }
        },
    }


class QueryGenerator:
    def __init__(self, model: LanguageModel):
        self.model = model
        self.instructions = query_instructions()
        self.schema = query_schema()

    def generate(self, context: NormalizedInput) -> str:
        message = query_message(context)
        try:
            return self.model.generate(
                instructions=self.instructions, message=message, schema=self.schema
            )
        except ModelError as exc:
            raise ModelError(f"Lỗi model viết truy vấn. {exc}") from None

    def propose(self, context: NormalizedInput) -> tuple[QueryDraft, ...]:
        answer = self.generate(context)
        try:
            return QueryOutput.model_validate_json(answer).search_needs
        except ValidationError:
            raise InvalidExtraction("Phản hồi của model viết truy vấn không hợp lệ.") from None
