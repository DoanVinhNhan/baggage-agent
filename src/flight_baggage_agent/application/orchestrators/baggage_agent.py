"""Single-model orchestration with strict answers and optional development previews."""

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from importlib.resources import files

from pydantic import ValidationError
from pydantic_core import to_jsonable_python

from flight_baggage_agent.application.ports.agent import AgentModel, Library, ToolChoice, WebSearch
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.application.queries.agent_sources import (
    Citation,
    Sources,
    redact,
    segment,
)
from flight_baggage_agent.application.queries.agent_tools import (
    TOOLS,
    Calculate,
    Finish,
    GetBags,
    GetFlight,
    Query,
    Read,
    Update,
    Web,
    declaration,
)
from flight_baggage_agent.domain.models.base import unique_ids
from flight_baggage_agent.domain.models.trip import Trip
from flight_baggage_agent.domain.services.packing import Limits, Piece, assess


@dataclass
class Session:
    trip: Trip = field(default_factory=Trip)
    pieces: tuple[Piece, ...] = ()
    history: list[tuple[str, str]] = field(default_factory=list)

    def __post_init__(self):
        unique_ids(tuple(p.name for p in self.pieces), "name")


@dataclass(frozen=True)
class Answer:
    text: str
    citations: dict[str, Citation]
    requests: int
    searches: list[dict]
    actions: list[str]
    kind: str

    def render(self):
        lines = [self.text]
        if self.kind == "draft":
            lines += ["", "Bản thử nghiệm. Chưa kiểm tra câu trả lời và trích dẫn."]
        elif any(c.advisory for c in self.citations.values()):
            lines += ["", "Thông tin tham khảo. Nguồn hoặc phạm vi áp dụng còn cần xác minh."]
        if self.citations:
            lines += ["", "Nguồn đối chiếu"]
            for ref, c in self.citations.items():
                suffix = f" · Phiên bản {c.version}" if c.version else ""
                lines.append(f"[{ref}] {c.title} · {c.locator}{suffix}")
                if c.url:
                    lines.append(c.url)
        return "\n".join(lines)


class Turn:
    def __init__(self, session: Session, sources: Sources):
        self.trip = session.trip
        self.bags = {p.name: p for p in session.pieces}
        self.sources = sources
        self.actions = []
        self.calculated = []
        self.updated = False
        self.loaded_guidance = set()

    def update(self, args: Update):
        previous = self.bags.get(args.name)
        if previous and args.baggage_type != previous.baggage_type:
            raise ValueError("Tên kiện đã có ở loại hành lý khác.")
        if args.remove:
            if not previous:
                raise ValueError("Không tìm thấy kiện.")
            del self.bags[args.name]
        else:
            if not previous and len(self.bags) >= 30:
                raise ValueError("Quá nhiều kiện.")
            current = previous.model_dump() if previous else {}
            fields = args.model_dump(exclude_none=True, exclude={"remove"})
            if (
                previous
                and args.items is not None
                and args.items != previous.items
                and args.weight_kg is None
            ):
                current["weight_kg"] = None
            self.bags[args.name] = Piece.model_validate({**current, **fields})
        self.updated = True
        self.calculated.clear()
        return {"pieces": list(self.bags.values())}

    def calculate(self, args: Calculate):
        leg = segment(self.trip, args.segment_id)
        limits = Limits.model_validate(args.model_dump(include=set(Limits.model_fields)))
        if leg and leg.purchased_allowance and args.baggage_type == "checked":
            ticket = Limits.ticket(leg.purchased_allowance).model_dump(exclude_none=True)
            if any(getattr(limits, k) not in (None, v) for k, v in ticket.items()):
                raise ValueError("Hạn mức khác với dữ kiện vé đã cung cấp.")
            limits = limits.model_copy(update=ticket)
        bags = args.bags if args.bags is not None else tuple(self.bags.values())
        unique_ids(tuple(p.name for p in bags), "name")
        result = assess(bags, args.baggage_type, limits)
        self.calculated.append(result)
        return result

    def execute(self, args):
        if isinstance(args, (Web, Query)):
            if (
                redact(args.query) != args.query
                or not args.query.isprintable()
                or any(x in args.query.lower() for x in ("://", "@", "site:", "www."))
            ):
                raise ValueError("Chỉ dùng từ khóa nghiệp vụ, không dùng định danh hoặc URL.")
            if isinstance(args, Web):
                return self.sources.online(args.query)
            return self.sources.search(args)
        if isinstance(args, Read):
            return self.sources.read(args.ref)
        if isinstance(args, GetFlight):
            return self.trip.model_dump(
                mode="json",
                exclude_none=True,
                exclude_defaults=True,
                exclude={
                    "segments": {
                        "__all__": {
                            "purchased_allowance": {"__all__": {"raw_value", "source", "method"}}
                        }
                    }
                },
            )
        if isinstance(args, GetBags):
            return {"pieces": list(self.bags.values())}
        if isinstance(args, Update):
            return self.update(args)
        if isinstance(args, Calculate):
            return self.calculate(args)
        raise ValueError("Công cụ chưa được hỗ trợ.")

    def draft(self, prose: str, count: int) -> Answer:
        # Preserve the model's prose. Only link references returned in this turn.
        refs = re.findall(r"\[(S[1-9][0-9]*)\]", prose)
        return Answer(
            prose,
            {r: self.sources.refs[r] for r in refs if r in self.sources.refs},
            count,
            self.sources.trace,
            self.actions,
            "draft",
        )

    def finish(self, args: Finish, count: int):
        prose = args.answer
        refs = dict.fromkeys(re.findall(r"\[(S[1-9][0-9]*)\]", prose))
        remainder = re.sub(r"\[S[1-9][0-9]*\]", "", prose)
        if re.search(r"[\[\]]|https?:|www\.|://", remainder, re.IGNORECASE) or any(
            ref not in self.sources.refs for ref in refs
        ):
            raise ValueError("Chỉ dẫn [S…] đã nhận, không tự ghi đường dẫn.")
        if args.kind == "policy" and not refs:
            raise ValueError("Kết luận về quy định cần có nguồn trong lượt này.")
        if args.kind == "clarify" and prose.count("?") != 1:
            raise ValueError("Hãy hỏi một câu làm rõ.")
        if args.kind == "calculation" and not self.calculated:
            raise ValueError("Cần thực hiện phép tính trước khi trả kết quả.")
        if args.kind == "inventory" and not (self.bags or self.updated):
            raise ValueError("Chưa có thông tin kiểm kê.")
        if args.kind == "policy":
            # Cover the latest inventory per type, even when the same items appear in different bags.
            by_type = {c["baggage_type"]: c for c in self.calculated}
            expected = Counter(
                item
                for check in by_type.values()
                for row in check["pieces"]
                for item in row["items"]
            )
            if expected - Counter(args.checked_items):
                raise ValueError("Còn vật phẩm chưa kiểm tra. Nêu rõ phần còn thiếu.")
        return Answer(
            prose,
            {r: self.sources.refs[r] for r in refs},
            count,
            self.sources.trace,
            self.actions,
            args.kind,
        )


class BaggageAgent:
    def __init__(
        self,
        model: AgentModel,
        library: Library,
        *,
        top_k: int = 3,
        max_requests: int = 4,
        web: WebSearch | None = None,
        trace=None,
        strict: bool = True,
    ):
        if not 1 <= top_k <= 50 or max_requests < 1 or (strict and max_requests > 8):
            raise ValueError("Giới hạn gọi hoặc số đoạn không hợp lệ.")
        self.strict = strict
        self.trace = trace
        self.model = model
        self.library = library
        self.top_k = top_k
        self.max_requests = max_requests
        self.web = web

    def ask(self, question: str, session: Session | None = None) -> Answer:
        if not question.strip() or len(question) > 12000:
            raise ValueError("Câu hỏi cần từ 1 đến 12000 ký tự.")
        session = session or Session()
        turn = Turn(session, Sources(self.library, session.trip, self.top_k, self.web))
        skills = files("flight_baggage_agent.application.skills")
        instructions = skills.joinpath("agent.md").read_text(encoding="utf-8")
        if self.strict:
            instructions += "\n" + skills.joinpath("finish.md").read_text(encoding="utf-8")
            ending = "dành lượt cuối cho finish."
        else:
            ending = (
                "trả lời trực tiếp bằng văn bản khi đã đủ thông tin. "
                "Dẫn [S1] cho ý có nguồn. Nếu thiếu căn cứ, nêu rõ phần chưa biết."
            )
        instructions += f"\nHôm nay {date.today()}. Tối đa {self.max_requests} lượt, {ending}"
        functions = [
            declaration(n)
            for n in TOOLS
            if (self.web or n != "search_web") and (self.strict or n != "finish")
        ]
        chat = self.model.start(instructions, functions)
        text = redact(question)
        if self.trace:
            self.trace({"instructions": instructions, "functions": functions})
        prompt = json.dumps(
            {
                "question": text,
                "history": session.history[-5:],
                "segments": [s.segment_id for s in session.trip.segments],
                "bags": [b.name for b in session.pieces],
            },
            ensure_ascii=False,
        )

        def commit(answer: Answer) -> Answer:
            session.pieces = tuple(turn.bags.values())
            previous = re.sub(r"\[S\d+\]", "", redact(answer.text))
            session.history = (session.history + [(text, previous)])[-5:]
            return answer

        results = []
        for count in range(1, self.max_requests + 1):
            last = count == self.max_requests or len(turn.actions) >= 16
            choice: ToolChoice = "required" if self.strict else ("none" if last else "auto")
            if self.trace:
                self.trace(
                    {
                        "request": count,
                        "tool_choice": choice,
                        "input": json.loads(prompt) if count == 1 else results,
                    }
                )
            calls = chat.step(prompt if count == 1 else None, results, tool_choice=choice)
            if isinstance(calls, str):
                if self.strict or not calls.strip():
                    raise ModelError("Model chưa trả lời đúng định dạng.")
                if self.trace:
                    self.trace({"answer": calls})
                return commit(turn.draft(calls, count))
            if self.trace:
                self.trace({"calls": [{"name": c.name, "args": c.args} for c in calls]})
            if not self.strict:
                # Some providers still emit a finish call instead of plain text.
                for call in calls:
                    prose = call.args.get("answer")
                    if call.name == "finish" and isinstance(prose, str) and prose.strip():
                        turn.actions.append("finish")
                        return commit(turn.draft(prose, count))
                if last:
                    names = ", ".join(c.name if c.name in TOOLS else "không rõ" for c in calls)
                    raise ModelError(
                        f"Lượt {count} chưa có văn bản trả lời. "
                        f"Model yêu cầu công cụ {names or 'không rõ'}."
                    )
            if not calls or (
                self.strict and (len(calls) > 8 or len(turn.actions) + len(calls) > 16)
            ):
                raise ModelError("Số yêu cầu công cụ vượt giới hạn hoặc rỗng.")
            if (
                self.strict
                and count == self.max_requests
                and (len(calls) != 1 or calls[0].name != "finish")
            ):
                break
            results = []
            for index, call in enumerate(calls):
                if not self.strict and (index >= 8 or len(turn.actions) >= 16):
                    results.append({"error": "Đã đủ số thao tác. Trả lời từ dữ liệu hiện có."})
                    continue
                if call.name not in TOOLS or (call.name == "search_web" and not self.web):
                    if self.strict:
                        raise ModelError("Model yêu cầu công cụ không khả dụng.")
                    results.append({"error": "Công cụ không khả dụng."})
                    continue
                turn.actions.append(call.name)
                try:
                    args = TOOLS[call.name].model_validate(call.args)
                    if isinstance(args, Finish):
                        if len(calls) != 1:
                            raise ValueError("Hãy xem kết quả công cụ rồi gọi finish riêng.")
                        return commit(turn.finish(args, count))
                    data = turn.execute(args)
                    if (
                        isinstance(args, (Calculate, Query))
                        and args.guidance
                        and args.guidance not in turn.loaded_guidance
                    ):
                        data["guidance"] = (
                            files("flight_baggage_agent.application.skills")
                            .joinpath("guides", args.guidance + ".md")
                            .read_text(encoding="utf-8")
                            .strip()
                        )
                        turn.loaded_guidance.add(args.guidance)
                    results.append(to_jsonable_python(data))
                except ValidationError as exc:
                    results.append(
                        {
                            "error": "Kiểm tra lại tham số",
                            "fields": [list(e["loc"]) for e in exc.errors()[:4]],
                        }
                    )
                except ValueError as exc:
                    results.append({"error": str(exc)})
            if count == self.max_requests - 1 or (not self.strict and len(turn.actions) >= 16):
                for response in results:
                    response["next"] = (
                        "Lượt cuối. Hãy gọi finish với dữ liệu đã có."
                        if self.strict
                        else "Trả lời ngay bằng văn bản dựa trên dữ liệu đã có."
                    )
        raise ModelError(
            f"Đã dừng ở giới hạn {self.max_requests} lượt. Chưa có câu trả lời hợp lệ."
        )
