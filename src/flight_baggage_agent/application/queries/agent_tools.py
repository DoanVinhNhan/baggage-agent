"""Small, typed tool boundaries. Only the final prose is displayed to the passenger."""

from datetime import date
from typing import Annotated, Literal

from pydantic import Field, model_validator
from pydantic.json_schema import SkipJsonSchema

from flight_baggage_agent.domain.models.base import DomainModel, Text
from flight_baggage_agent.domain.models.intent import BaggageType
from flight_baggage_agent.domain.models.trip import CarrierCode, CountryCode
from flight_baggage_agent.domain.services.packing import Limits, Piece, Sides, Size


class Query(DomainModel):
    """Mỗi truy vấn phải là một câu hoàn chỉnh, có nghĩa độc lập. Truy vấn đầu tiên diễn đạt đầy đủ vấn đề hành khách cần kiểm chứng. Có thể dùng nhiều truy vấn với từ đồng nghĩa, tên nhóm hoặc loại vật phẩm hay các khía cạnh khác của vấn đề. Tối đa 8 truy vấn mới cho mỗi câu hỏi. Chỉ lọc theo dữ kiện đã biết. Mã hãng và mã nước gồm hai ký tự."""

    queries: tuple[Annotated[Text, Field(max_length=260)], ...] = Field(min_length=1, max_length=8)
    baggage_type: BaggageType | None = None
    segment_id: Text | None = None
    carrier: CarrierCode | None = None
    flight_date: date | None = None
    country: CountryCode | None = None
    scope: Literal["all", "airline", "regulation", "customs"] = "all"

    # These options are internal. The agent searches all levels by default.
    level: SkipJsonSchema[Literal["auto", "document", "section", "chunk"]] = "auto"
    guidance: SkipJsonSchema[
        Literal["item-safety", "dangerous-goods", "international-travel"] | None
    ] = None

    @model_validator(mode="before")
    @classmethod
    def accept_legacy_query(cls, data):
        # Old recordings contain a single query. Only advertise queries to the model.
        if isinstance(data, dict) and "query" in data and "queries" not in data:
            data = data.copy()
            data["queries"] = [data.pop("query")]
        return data


class Research(Query):
    """Nghiên cứu từng vấn đề hành khách cần giải đáp. Tách riêng từng vật phẩm và từng hành động, kể cả mang theo và sử dụng. Chỉ lọc theo dữ kiện đã biết."""

    queries: tuple[Annotated[Text, Field(max_length=512)], ...] = Field(
        alias="questions", min_length=1, max_length=8,
        description="1–8 câu hỏi độc lập. Mỗi câu giữ đặc điểm, số đo và mục đích. Để tên hãng và ngày bay ở bộ lọc.",
    )
    carrier: CarrierCode | None = Field(None, description="Mã hãng khai thác, 2 ký tự.")
    country: CountryCode | None = Field(
        None, description="Mã nước áp dụng chung, 2 ký tự. Tách riêng câu hỏi về nhập cảnh nước đến."
    )
    flight_date: date | None = Field(None, description="Chỉ điền khi khách cho biết ngày bay.")


QuestionPair = Annotated[
    tuple[Annotated[Text, Field(max_length=512)], ...],
    Field(min_length=2, max_length=2, description="Hai câu độc lập theo thứ tự nhóm, cụ thể."),
]


class BranchSearch(Research):
    """Tra một vấn đề bằng hai câu. Câu đầu hỏi theo nhóm, câu sau hỏi trường hợp cụ thể."""

    queries: QuestionPair = Field(alias="questions")


class SelectBranches(BranchSearch):
    """Chọn nhóm theo nghĩa của lời khách và tra hai câu theo thứ tự tổng quát, cụ thể."""

    nodes: tuple[Annotated[int, Field(strict=True, ge=1)], ...] = Field(
        max_length=8, description=(
            "Chọn số nút theo nghĩa của vật phẩm và nghiệp vụ khách hỏi. Nếu thiếu tên riêng, chọn nhóm cha "
            "phù hợp. Nếu chưa có nhóm phù hợp, gửi danh sách rỗng và mô tả nhóm trong group."
        ),
    )
    group: Text | None = Field(
        None, max_length=160, description=(
            "Mô tả nhóm tự suy ra từ đặc tính đã biết khi danh mục chưa bao quát. Có thể đi kèm nút nghiệp vụ."
        ),
    )


class Read(DomainModel):
    """Đọc một hoặc nhiều mã. D trả tóm tắt và mục lục, H trả tóm tắt và danh sách đoạn, C trả nguyên văn kèm tóm tắt hai đoạn liền kề."""

    refs: tuple[Annotated[Text, Field(pattern=r"^[DHC][1-9][0-9]*$")], ...] = Field(min_length=1)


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
    guidance: SkipJsonSchema[Literal["baggage-assessment", "baggage-repacking"] | None] = None


class Finish(DomainModel):
    """Kết thúc bằng câu trả lời hoàn chỉnh. Chép nguyên citation của đoạn gốc ngay sau ý có căn cứ. Dùng checked_items khi xét cả hành lý."""

    kind: Literal["policy", "clarify", "insufficient", "calculation", "inventory"]
    answer: Text = Field(max_length=6500)
    checked_items: tuple[Text, ...] = ()


TOOLS = {
    "search_knowledge": Query,
    "research": Research,
    "read": Read,
    "get_flight_context": GetFlight,
    "get_baggage": GetBags,
    "update_baggage": Update,
    "calculate_baggage": Calculate,
    "search_web": Web,
    "finish": Finish,
}


def declaration(name: str, *, segments: tuple[str, ...] = (), parallel=False, paired=False, selecting=False) -> dict:
    """Inline the short acyclic argument types. Keep validation constraints local."""
    if selecting and name == "research":
        tool = SelectBranches
    elif (parallel or paired) and name == "research":
        tool = BranchSearch
    else:
        tool = TOOLS[name]
    schema = tool.model_json_schema()
    if "segment_id" in schema["properties"]:
        if len(segments) > 1:
            schema["properties"]["segment_id"] = {"type": "string", "enum": list(segments)}
            schema["required"].append("segment_id")
        else:
            del schema["properties"]["segment_id"]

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
        if "description" in s and "properties" not in s:
            result["description"] = s["description"]
        if "properties" in s:
            result["additionalProperties"] = False
            result["properties"] = {k: compact(v) for k, v in s["properties"].items()}
        if "items" in s:
            result["items"] = compact(s["items"])
        return result

    description = tool.__doc__
    parameters = compact(schema)
    if paired and issubclass(tool, BranchSearch):
        parameters["properties"]["questions"].update(
            minItems=2, maxItems=2,
            description=(
                "Hai câu hỏi hoàn chỉnh, độc lập, cùng giữ đúng ý định của khách. "
                "Câu đầu thay tên vật bằng nhóm và giữ nguyên hành động cần xác minh. "
                "Câu sau hỏi về chính hành động đó với vật phẩm và dữ kiện cụ thể."
            ),
        )
    if tool is SelectBranches:
        parameters["properties"]["nodes"].update(maxItems=8)
    return {"name": name, "description": description, "parametersJsonSchema": parameters}
