"""Server-selected instructions and available actions for one baggage turn."""

from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from flight_baggage_agent.application.ports.baggage import Capability

SKILLS = files("flight_baggage_agent.application.skills")
ITEM_GUIDES = ("item-safety", "dangerous-goods")
LIMIT_GUIDES = ("baggage-assessment", "baggage-repacking")


@dataclass(frozen=True)
class AgentProfile:
    capability: Capability
    guides: tuple[str, ...]
    focus: str = ""

    def allows(self, tool: str) -> bool:
        if tool == "search_web":
            return self.capability is Capability.AGENT
        if tool == "calculate_baggage":
            return self.capability is not Capability.CHECK
        return True

    @property
    def scopes(self) -> tuple[str, ...]:
        if self.capability is Capability.ALLOWANCE:
            return ("all", "airline")
        if self.capability is Capability.CHECK:
            return ("all", "airline", "regulation")
        return ("all", "airline", "regulation", "customs")

    @property
    def kinds(self):
        kinds = ["policy", "clarify", "insufficient", "inventory"]
        if self.allows("calculate_baggage"):
            kinds.append("calculation")
        return kinds

    def instructions(self, *, parallel: bool) -> str:
        common = SKILLS.joinpath("agent.md").read_text(encoding="utf-8")
        if self.capability is Capability.AGENT:
            common += "\nĐối chiếu từng vật. Phân biệt vận chuyển, sử dụng và nhập cảnh."
            if not parallel:
                return common
        guidance = (
            SKILLS.joinpath("guides", name + ".md").read_text(encoding="utf-8").strip()
            for name in self.guides
        )
        return "\n".join((common, self.focus, *guidance))

    def research_instructions(self) -> str:
        prompt = SKILLS.joinpath("research.md").read_text(encoding="utf-8")
        if self.capability is not Capability.ALLOWANCE:
            prompt += " Giữ nguyên vật phẩm, đặc điểm và mục đích sử dụng mà hành khách cung cấp."
        if self.allows("calculate_baggage"):
            prompt += " Tính hạn mức bằng công cụ cho từng kiện và tổng."
        return prompt

    def finish_instructions(self):
        prompt = SKILLS.joinpath("finish.md").read_text(encoding="utf-8")
        if self.allows("calculate_baggage"):
            prompt += " Dùng calculation cho phép tính thuần túy."
        if self.capability is not Capability.ALLOWANCE:
            prompt += " Khi kiểm tra toàn bộ, liệt kê đúng tên các vật đã kiểm tra trong checked_items."
        return prompt

    def adapt(self, spec):
        if not self.focus:
            return spec
        name = spec["name"]
        properties = spec["parametersJsonSchema"]["properties"]
        if name == "finish":
            properties["kind"]["enum"] = self.kinds
            if self.capability is Capability.ALLOWANCE:
                spec["description"] = "Trả kết quả hạn mức và trích dẫn căn cứ cho quyền lợi theo vé."
                del properties["checked_items"]
        elif name in {"search_knowledge", "research"}:
            if self.capability is Capability.ALLOWANCE:
                spec["description"] = "Tra quyền lợi hành lý, hạn mức và phí theo vé, hãng và chặng."
            properties["scope"]["enum"] = list(self.scopes)
            properties["country"]["description"] = "Mã nước áp dụng, 2 ký tự."
        return spec


@cache
def profile_for(capability: Capability) -> AgentProfile:
    if capability is Capability.AGENT:
        return AgentProfile(capability, ITEM_GUIDES + LIMIT_GUIDES + ("international-travel",))
    if capability is Capability.CHECK:
        guides = ITEM_GUIDES
        focus = (
            "Chỉ kiểm tra từng vật hoặc cả kiện về cách mang, đóng gói, sử dụng và an toàn "
            "theo chặng. Tách xách tay, ký gửi và mang trên người. Giữ các giới hạn riêng "
            "cho vật phẩm. Để phần tính hạn mức theo vé cho dịch vụ kiểm tra tổng hợp."
        )
    elif capability is Capability.ALLOWANCE:
        guides = LIMIT_GUIDES
        focus = (
            "Chỉ đối chiếu hạn mức hành lý theo vé và chặng. Phân biệt số kiện, kích thước, "
            "khối lượng từng kiện và tổng. Dùng các kiện tạm để tính khi khách chỉ "
            "hỏi giả định. Tách phép tính theo dữ kiện khách đưa khỏi chính sách của hãng. "
            "Không suy ra hạng vé hoặc kết luận vật phẩm được phép vận chuyển."
        )
    else:
        raise ValueError("Capability này không thuộc Baggage Agent.")
    focus += (
        " Chỉ tra cứu và trả lời phần thuộc phạm vi trên. Nếu còn ý khác, nêu phần chưa "
        "kiểm tra và gợi ý kiểm tra hành lý tổng hợp. Giữ nguyên cảnh báo an toàn khẩn cấp."
    )
    return AgentProfile(capability, guides, focus)
