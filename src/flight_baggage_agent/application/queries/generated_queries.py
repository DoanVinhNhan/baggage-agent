"""The model proposes search text. The application owns identifiers and filters."""

import re
from typing import Annotated, Literal
from unicodedata import normalize

from pydantic import Field, StringConstraints

from flight_baggage_agent.application.ports.language_model import InvalidExtraction
from flight_baggage_agent.domain.models.base import DomainModel, Text
from flight_baggage_agent.domain.models.input import NormalizedInput
from flight_baggage_agent.domain.models.item import Item

QueryText = Annotated[str, StringConstraints(min_length=3, max_length=320)]


class QueryDraft(DomainModel):
    item_id: Text | None = None
    baggage_id: Text | None = None
    purpose: Literal[
        "carriage",
        "airline_policy",
        "volume",
        "packaging",
        "odour",
        "battery",
        "capacity",
        "blade",
        "medical",
        "location",
        "special",
        "exception",
        "weight",
        "allowance",
        "piece_limits",
        "infant",
        "transit",
        "import",
        "other",
    ]
    vi: QueryText
    en: QueryText
    broader: QueryText | None = None


class QueryOutput(DomainModel):
    search_needs: tuple[QueryDraft, ...] = Field(min_length=1, max_length=48)


def _key(text: str) -> str:
    return " ".join(normalize("NFC", text).casefold().split())


def searchable(item: Item) -> bool:
    return bool(item.normalized_name) and any(
        not c.needs_confirmation for c in item.classifications
    )


def _check_text(text: str, original: str) -> None:
    # Keep obvious identifiers and verbatim requests out of embedding calls.
    if (
        any(not c.isprintable() for c in text)
        or re.search(
            r"@|https?://|\b(?:pnr|mã đặt chỗ|booking reference)\b|\d{9,}", text, re.IGNORECASE
        )
        or original.rstrip("?.!") == _key(text).rstrip("?.!")
    ):
        raise InvalidExtraction("Truy vấn chứa câu gốc, định danh hoặc nội dung không hợp lệ.")


def validate_drafts(
    context: NormalizedInput, drafts: tuple[QueryDraft, ...], *, has_import: bool
) -> tuple[QueryDraft, ...]:
    """Check scope before doing any retrieval. No keyword templates in this path."""
    if not drafts:
        raise InvalidExtraction("Mô hình không tạo truy vấn cho yêu cầu đã xác định.")
    whole = bool(context.intent and context.intent.whole_baggage)
    items = {i.item_id for i in context.items if searchable(i)}
    original = _key(context.original_input.raw_text)
    accepted = {}
    for draft in drafts:
        item, bag, purpose = draft.item_id, draft.baggage_id, draft.purpose
        if purpose in {"allowance", "infant", "piece_limits"}:
            valid = whole and item is None
            if purpose == "infant":
                passenger = context.passenger or context.original_input.passenger
                valid = valid and bool(passenger and passenger.accompanied_infant.value)
            if purpose == "piece_limits" and context.baggage_ids:
                valid = valid and bag in context.baggage_ids
            else:
                valid = valid and bag is None
        elif purpose == "transit":
            valid = len(context.segment_ids) > 1 and bag is None and (item is None or item in items)
        else:
            valid = item in items and bag is None and (purpose != "import" or has_import)
        if not valid:
            raise InvalidExtraction(
                "Mục đích hoặc đối tượng truy vấn không khớp với hành lý và hành trình."
            )
        for text in (draft.vi, draft.en, draft.broader):
            if text:
                _check_text(text, original)
        primary = {_key(draft.vi), _key(draft.en)}
        if len(primary) < 2:
            raise InvalidExtraction("Cần hai truy vấn tiếng Việt và tiếng Anh riêng biệt.")
        if draft.broader and _key(draft.broader) in primary:
            draft = draft.model_copy(update={"broader": None})
        key = (item, bag, purpose, _key(draft.vi), _key(draft.en))
        accepted.setdefault(key, draft)

    result = tuple(accepted.values())
    if items - {d.item_id for d in result if d.purpose not in {"import", "transit"}}:
        raise InvalidExtraction("Thiếu truy vấn cho vật đã xác định.")
    if whole:
        planned = {d.baggage_id for d in result if d.purpose == "piece_limits"}
        if not any(d.purpose == "allowance" for d in result) or planned != (
            context.baggage_ids or {None}
        ):
            raise InvalidExtraction("Thiếu truy vấn về hạn mức chung hoặc giới hạn từng kiện.")
    return result
