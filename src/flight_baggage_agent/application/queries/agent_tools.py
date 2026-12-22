"""Small, typed tool boundaries. Only the final prose is displayed to the passenger."""

from datetime import date
from typing import Literal

from pydantic import Field

from flight_baggage_agent.domain.models.base import DomainModel, Text
from flight_baggage_agent.domain.models.intent import BaggageType
from flight_baggage_agent.domain.models.trip import CarrierCode, CountryCode
from flight_baggage_agent.domain.services.packing import Limits, Piece, Sides, Size


class Query(DomainModel):
    """Tìm quy định bằng cụm từ ngắn. Gọi nhiều lần cùng lượt nếu cần. Dùng mã hãng khai thác IATA, mã nước hai chữ và ngày YYYY-MM-DD khi đã biết."""

    query: Text = Field(max_length=260)
    baggage_type: BaggageType
    segment_id: Text | None = None
    carrier: CarrierCode | None = None
    flight_date: date | None = None
    country: CountryCode | None = None
    scope: Literal["all", "airline", "regulation", "customs"] = "all"
    guidance: Literal["item-safety", "dangerous-goods", "international-travel"] | None = Field(
        None, description="Chỉ chọn khi cần hướng dẫn chuyên môn."
    )


class Read(DomainModel):
    """Đọc tiếp hai đoạn liền kề cùng tài liệu với mã nguồn đã tìm được."""

    ref: Text


class Web(DomainModel):
    """Tìm trên các trang chính thức nếu kho thiếu nguồn. Chỉ gửi từ khóa công khai."""

    query: Text = Field(max_length=180)


class GetFlight(DomainModel):
    """Đọc chặng bay, hãng khai thác và quyền lợi vé được ứng dụng cung cấp."""


class GetBags(DomainModel):
    """Đọc các kiện hiện có và danh sách đồ trong từng kiện."""


class Update(DomainModel):
    """Thêm hoặc sửa một kiện theo yêu cầu rõ ràng. Chỉ truyền giá trị mới, danh sách items thay toàn bộ đồ của kiện."""

    name: Text
    baggage_type: BaggageType
    weight_kg: Size | None = None
    dimensions_cm: Sides | None = None
    items: tuple[Text, ...] | None = Field(None, max_length=100)
    remove: bool = Field(False, strict=True)


class Calculate(Limits):
    """Tính hạn mức một loại hành lý. Dùng kiện trong phiên hoặc danh sách tạm. Chỉ dùng giới hạn từ vé, người dùng hoặc nguồn."""

    baggage_type: BaggageType
    segment_id: Text | None = None
    bags: tuple[Piece, ...] | None = Field(None, max_length=30)
    guidance: Literal["baggage-assessment", "baggage-repacking"] | None = Field(
        None, description="Chỉ chọn khi cần hướng dẫn chuyên môn."
    )


class Finish(DomainModel):
    """Kết thúc bằng câu trả lời hoàn chỉnh. Viết mã nguồn ngay trong câu như [S1]. Dùng checked_items khi xét cả hành lý."""

    kind: Literal["policy", "clarify", "insufficient", "calculation", "inventory"]
    answer: Text = Field(max_length=6500)
    checked_items: tuple[Text, ...] = ()


TOOLS = {
    "search_knowledge": Query,
    "read_document": Read,
    "get_flight_context": GetFlight,
    "get_baggage": GetBags,
    "update_baggage": Update,
    "calculate_baggage": Calculate,
    "search_web": Web,
    "finish": Finish,
}


def declaration(name: str) -> dict:
    """Inline the short acyclic argument types. Keep validation constraints local."""
    tool = TOOLS[name]
    schema = tool.model_json_schema()

    def compact(s):
        if "$ref" in s:
            return compact(schema["$defs"][s["$ref"].split("/")[-1]])
        if "anyOf" in s:
            variants = [v for v in s["anyOf"] if v.get("type") != "null"]
            field = {"type": "number"} if len(variants) > 1 else compact(variants[0])
            if "description" in s:
                field["description"] = s["description"]
            return field
        if "prefixItems" in s:
            return {
                "type": "array",
                "items": {"type": "number"},
                "description": "Ba chiều tính bằng cm.",
            }
        result = {k: s[k] for k in ("type", "required", "enum", "format") if k in s}
        if "properties" in s:
            result["properties"] = {k: compact(v) for k, v in s["properties"].items()}
        if "items" in s:
            result["items"] = compact(s["items"])
        return result

    return {"name": name, "description": tool.__doc__, "parametersJsonSchema": compact(schema)}
