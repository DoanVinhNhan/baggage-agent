"""Small tool schemas for the assistant. No transport IDs are supplied by the model."""

import re

from flight_baggage_agent.application.queries.agent_sources import validate_terms
from flight_baggage_agent.application.queries.assistant_services import SERVICES
from flight_baggage_agent.application.queries.assistant_skills import LOAD_SKILL, catalogue

EXPERT = "consult_baggage_agent"
CLARIFY = "ask_for_details"


def _tool(name, description, field, schema):
    return {"name": name, "description": description,
            "parametersJsonSchema": {"type": "object", "properties": {field: schema},
                                     "required": [field], "additionalProperties": False}}


def _agent(name, purpose):
    return _tool(name, purpose + " Hãy nhập câu hỏi hoàn chỉnh để sử dụng.",
                 "question", {"type": "string"})


def declarations(available, *, specialist=True, loaded=(), inbound=False):
    tools = []
    if specialist:
        tools.append(_agent(EXPERT, "Kiểm tra vật phẩm, quản lý hành lý và tra cứu quy định hàng không."))
    tools.extend(_agent(key, SERVICES[key].purpose) for key in available)
    if inbound:
        tools.append(_agent(CLARIFY, "Kết thúc lượt với một câu hỏi làm rõ cho bên gọi. Gọi riêng."))
    skills = [s for s in catalogue(available).values() if s.name not in loaded]
    if skills:
        descriptions = "\n".join(f"{s.name} — {s.description}" for s in skills)
        tools.append(_tool(LOAD_SKILL, "Đọc hướng dẫn nghiệp vụ theo tên.\n" + descriptions,
                           "name", {"type": "string", "enum": [s.name for s in skills]}))
    return tools


def agent_question(args, *, external):
    value = args.get("question")
    if set(args) != {"question"} or not isinstance(value, str) or not value.strip() or len(value) > 12000:
        raise ValueError("Câu hỏi không hợp lệ.")
    if external:
        validate_terms([value.replace("\n", " ").replace("\r", " ")])
    return value


# This is a second line of defence against free-form policy or citations from the outer model.
_RESTRICTED = re.compile(
    r"\[\s*[DWHC]\d|https?://|\b(?:được phép|bị cấm|không được mang|cấm mang|cấm vận chuyển|"
    r"phải ký gửi|chỉ được|cho phép mang|theo quy định|vượt quá|quy định rằng|"
    r"có thể (?:mang|xách tay|ký gửi)|hợp để xách tay|không bị hạn chế|"
    r"được (?:mang|xách tay|ký gửi)|bắt buộc (?:xách tay|ký gửi)|đã (?:thêm|ghi|cập nhật|xóa))\b"
    r"|\d\s*(?:ml|kg|wh|cm|mah)\b|(?:tối đa|giới hạn|không quá)\s*\d", re.I,
)


def unsupported_claim(answer):
    return (answer.kind == "insufficient" and not answer.citations
            and bool(_RESTRICTED.search(answer.text)))


def evidence_error(text, answers):
    """Check provenance, leaving phrasing and presentation to the assistant."""
    references = {ref for answer in answers for ref in answer.citations}
    cited = set(re.findall(r"\[([DWHC]\d+[^\]]*)\]", text))
    if cited - references:
        return "Có trích dẫn chưa được cung cấp. Chỉ dùng nguồn đã nhận."
    if not references and re.search(
        r"(?i)\b(?:được phép (?:mang|ký gửi|xách tay)|cấm (?:mang|ký gửi)|không được (?:mang|ký gửi)|"
        r"chỉ được (?:mang|xách tay)|phải ký gửi|theo quy định.{0,35}\d|tối đa \d+ ?(?:kg|ml|wh))\b", text
    ):
        return "Chưa có nguồn chuyên gia cho kết luận vận chuyển. Kiểm tra hoặc nêu rõ điều chưa biết."
    return None


def missing_fare(question, evidence):
    """Reject a new fare assumption, never rewrite the proposed question."""
    cabins = re.findall(
        r"(?i)\b(?:hạng\s+(?:phổ thông(?: đặc biệt)?|thương gia|nhất|economy|business|first class))\b",
        question,
    )
    return any(c.casefold() not in evidence.casefold() for c in cabins)
