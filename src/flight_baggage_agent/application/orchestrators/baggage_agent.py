"""Single-model orchestration with strict answers and optional development previews."""

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from pydantic import ValidationError
from pydantic_core import to_jsonable_python

from flight_baggage_agent.application.orchestrators.parallel_research import (
    PARALLEL_REQUESTS,
    ParallelResearch,
)
from flight_baggage_agent.application.ports.agent import (
    AgentModel, ImageTurns, InputImage, Library, ToolChoice, WebSearch,
)
from flight_baggage_agent.application.ports.baggage import Capability
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.application.ports.retriever import CandidateThresholds, SearchOptions
from flight_baggage_agent.application.queries.agent_profiles import SKILLS, AgentProfile, profile_for
from flight_baggage_agent.application.queries.agent_sources import (
    CITATION,
    REFERENCE_MARK,
    Citation,
    SourceMemory,
    Sources,
    model_result,
    redact,
    segment,
    validate_terms,
)
from flight_baggage_agent.application.queries.agent_tools import (
    TOOLS,
    BranchSearch,
    Calculate,
    Finish,
    GetBags,
    GetFlight,
    Query,
    Read,
    SelectBranches,
    Update,
    Web,
    declaration,
)
from flight_baggage_agent.application.queries.ontology import selected_branches, tree
from flight_baggage_agent.domain.models.base import unique_ids
from flight_baggage_agent.domain.models.trip import Trip
from flight_baggage_agent.domain.services.packing import Limits, Piece, assess

HISTORY_TURNS = 5
DEFAULT_MAX_REQUESTS = 8
DEFAULT_SEARCH_TOOL = "research"


@dataclass
class Session:
    trip: Trip = field(default_factory=Trip)
    pieces: tuple[Piece, ...] = ()
    history: list[tuple[str, str]] = field(default_factory=list)
    memory: SourceMemory = field(default_factory=SourceMemory, repr=False)
    image_history: ImageTurns = field(default=(), repr=False)

    def __post_init__(self):
        unique_ids(tuple(p.name for p in self.pieces), "name")
        if self.image_history and len(self.image_history) != len(self.history):
            raise ValueError("Ảnh phải gắn đúng lượt hội thoại.")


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
    def __init__(self, session: Session, sources: Sources, profile: AgentProfile):
        self.profile = profile
        self.trip = session.trip
        self.bags = {p.name: p for p in session.pieces}
        self.sources = sources
        self.actions = []
        self.calculated = []
        self.updated = False
        self.loaded_guidance = set(profile.guides) if profile.focus else set()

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

    def flight_context(self):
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

    def execute(self, args, *, visible: set[str] | None = None):
        if isinstance(args, Query) and args.scope not in self.profile.scopes:
            raise ValueError("Nguồn nằm ngoài phạm vi dịch vụ.")
        if isinstance(args, (Query, Calculate)) and args.guidance and args.guidance not in self.profile.guides:
            raise ValueError("Hướng dẫn nằm ngoài phạm vi dịch vụ.")
        if isinstance(args, (Web, Query)):
            terms = args.queries if isinstance(args, Query) else (args.query,)
            validate_terms(terms)
            if isinstance(args, Web):
                return self.sources.online(args.query)
            return self.sources.search(args, visible=visible)
        if isinstance(args, Read):
            return self.sources.read(args, offered=visible)
        if isinstance(args, GetFlight):
            return self.flight_context()
        if isinstance(args, GetBags):
            return {"pieces": list(self.bags.values())}
        if isinstance(args, Update):
            return self.update(args)
        if isinstance(args, Calculate):
            return self.calculate(args)
        raise ValueError("Công cụ chưa được hỗ trợ.")

    def answer_context(self, recalled: list[dict], results: list[dict], compact: bool) -> dict:
        """Rebuild evidence from successful results, never from the provider transcript."""
        passages = {row["ref"]: row for row in recalled}
        for result in results:
            for key in ("matches", "passages"):
                for row in result.get(key, ()):
                    if "text" in row:
                        passages.setdefault(row["ref"], row)
        rows = []
        for ref, row in passages.items():
            passage = {k: v for k, v in row.items() if k not in ("section_ref", "previous", "next", "section_summary", "doc_summary")}
            if self.sources.refs[ref].advisory:
                passage["advisory"] = True
            rows.append(passage)
        context = {
            "flight": self.flight_context(),
            "bags": to_jsonable_python(list(self.bags.values())),
            "calculations": to_jsonable_python(self.calculated),
            "passages": rows,
        }
        context = {k: v for k, v in context.items() if v}
        return model_result(context, compact)

    def draft(self, prose: str, count: int) -> Answer:
        # Preserve the model's prose. Only link references visible in this chat.
        return Answer(
            prose,
            self.sources.citations(prose),
            count,
            self.sources.trace,
            self.actions,
            "draft",
        )

    def finish(self, args: Finish, count: int):
        prose = args.answer
        refs = self.sources.citations(prose)
        remainder = CITATION.sub("", prose)
        if re.search(r"[\[\]]|https?:|www\.|://", remainder, re.IGNORECASE) or any(
            label not in refs for label in CITATION.findall(prose)
        ):
            raise ValueError("Chỉ dẫn nguyên trường citation của đoạn đã đọc, không tự ghi đường dẫn.")
        if args.kind == "policy" and not refs:
            raise ValueError("Kết luận về quy định cần có nguồn trong ngữ cảnh hiện tại.")
        if args.kind == "clarify" and prose.count("?") != 1:
            raise ValueError("Hãy hỏi một câu làm rõ.")
        if args.kind == "calculation" and not self.calculated:
            raise ValueError("Cần thực hiện phép tính trước khi trả kết quả.")
        if args.kind == "inventory" and not (self.bags or self.updated):
            raise ValueError("Chưa có thông tin kiểm kê.")
        if args.kind == "policy" and self.profile.capability is not Capability.ALLOWANCE:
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
            refs,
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
        max_requests: int | None = None,
        no_request_limit: bool = False,
        pipeline: str = "single",
        web: WebSearch | None = None,
        trace=None,
        strict: bool = True,
        compact_results: bool = False,
        document_context: bool = True,
        search_tool: str = DEFAULT_SEARCH_TOOL,
        search_options: SearchOptions | None = None,
    ):
        if pipeline not in ("single", "parallel"):
            raise ValueError("Luồng xử lý không hợp lệ.")
        self.pipeline = pipeline
        if search_options is None:
            configured = getattr(library, "search_options", None)
            search_options = configured if isinstance(configured, SearchOptions) else (
                SearchOptions.profile("v2") if pipeline == "parallel" else SearchOptions()
            )
        if no_request_limit and (pipeline != "parallel" or max_requests is not None):
            raise ValueError("--no-request-limit cần --pipeline parallel và dùng riêng với --max-requests.")
        if max_requests is None:
            max_requests = PARALLEL_REQUESTS if pipeline == "parallel" else DEFAULT_MAX_REQUESTS
        if pipeline == "parallel":
            search_options = search_options.model_copy(update={
                "thresholds": search_options.thresholds or CandidateThresholds(), "expansions": 0,
            })
            if not 6 <= max_requests <= 24:
                raise ValueError("Luồng parallel cần từ 6 đến 24 lượt gọi.")
            if web or search_tool != "research":
                raise ValueError("Luồng parallel dùng research trong kho và không dùng web.")
            if not search_options.ontology or not search_options.original:
                raise ValueError("Luồng parallel cần câu gốc và Ontology. Dùng --retrieval v2, v3 hoặc v4.")
        elif search_options.thresholds is not None:
            raise ValueError("Ngưỡng chọn đoạn chỉ dùng được trong luồng parallel.")
        if not 1 <= top_k <= 50 or max_requests < 1 or (
            pipeline == "single" and strict and max_requests > DEFAULT_MAX_REQUESTS
        ):
            raise ValueError("Giới hạn gọi hoặc số đoạn không hợp lệ.")
        self.strict = strict
        self.compact_results = compact_results
        if search_tool not in ("search_knowledge", "research"):
            raise ValueError("Công cụ tra cứu không hợp lệ.")
        self.search_tool = search_tool
        self.search_options = search_options
        self.document_context = document_context
        self.trace = trace
        self.model = model
        self.library = library
        self.top_k = top_k
        self.max_requests = None if no_request_limit else max_requests
        self.web = web

    def ask(
        self, question: str, session: Session | None = None, *, images: tuple[InputImage, ...] = (),
        capability: Capability = Capability.AGENT,
    ) -> Answer:
        if not question.strip() or len(question) > 12000:
            raise ValueError("Câu hỏi cần từ 1 đến 12000 ký tự.")
        session = session or Session()
        capability = Capability(capability)
        profile = profile_for(capability)
        library = self.library if capability is Capability.AGENT else self.library.for_capability(capability)
        web = self.web if profile.allows("search_web") else None
        sources = Sources(
            library, session.trip, self.top_k, web,
            document_context=self.document_context, memory=session.memory,
            question=question, options=self.search_options,
        )
        recalled = sources.restore()
        turn = Turn(session, sources, profile)
        common = profile.instructions(parallel=self.pipeline == "parallel")
        instructions = common + "\n" + profile.research_instructions()
        if self.strict:
            instructions += "\n" + profile.finish_instructions()
            ending = "dành lượt cuối cho finish."
        else:
            ending = "trả lời bằng văn bản, chép nguyên citation ngay sau ý có nguồn."
        instructions += f"\nHôm nay {date.today()}. Tối đa {self.max_requests} lượt, {ending}"
        synthesis = (
            common + f"\nHôm nay {date.today()}. Trả lời ngay bằng văn bản từ dữ liệu hiện có. "
            "Chép nguyên citation ngay sau ý có nguồn. Nếu thiếu căn cứ, nêu rõ phần chưa xác minh."
        )
        if not self.strict and self.max_requests == 1:
            instructions = synthesis
        paired = (
            self.pipeline == "single" and self.search_tool == "research"
            and self.search_options.ontology and (self.strict or self.max_requests != 1)
        )
        topics = library.topics() if paired else ()
        branches = []
        selection_prompt = instructions
        if paired:
            if not topics:
                raise ValueError("Thiếu cây Ontology cho luồng single.")
            guide = SKILLS.joinpath("guides", "ontology-research.md").read_text(encoding="utf-8")
            selection_prompt += f"\n{guide}\nCây Ontology kèm số nút.\n{tree(topics)}"
            instructions += (
                "\nCác nhánh và gợi ý chỉ định hướng tra cứu. Nếu cần tra thêm, gửi hai câu trong "
                "questions, một câu theo nhóm đã chọn và một câu theo trường hợp cụ thể."
            )
        segments = tuple(s.segment_id for s in session.trip.segments)
        declarations = {
            name: profile.adapt(declaration(
                name, segments=segments, parallel=self.pipeline == "parallel", paired=paired, selecting=bool(topics),
            ))
            for name in TOOLS
            if (name not in ("search_knowledge", "research") or name == self.search_tool)
            and profile.allows(name)
            and (web or name != "search_web")
            and (self.strict or name != "finish")
            and (name != "get_flight_context" or turn.trip != Trip())
        }

        def available(name: str) -> bool:
            return name in declarations and (name != "get_baggage" or bool(turn.bags))

        def active_functions() -> list[dict]:
            return [
                spec for name, spec in declarations.items()
                if available(name) and (name != "read" or sources.readable())
            ]

        functions = [] if not self.strict and self.max_requests == 1 else active_functions()

        def prior_answer(answer: str) -> str:
            # Inactive references must not look like usable evidence.
            valid = sources.citations(answer)
            if profile.focus and any(label not in valid for label in CITATION.findall(answer)):
                return "Căn cứ của lượt trước không khả dụng trong phạm vi hiện tại."
            return REFERENCE_MARK.sub(lambda m: m[0] if m[1] in valid else "", redact(answer))

        history = tuple((redact(q), prior_answer(a)) for q, a in session.history[-HISTORY_TURNS:])
        prior_images = session.image_history[-HISTORY_TURNS:] or ((),) * len(history)
        image_turns = (*prior_images, tuple(images))
        if any(image_turns) and self.trace:
            self.trace({"image_counts": [len(group) for group in image_turns]})
        # The model sees today's date in the system message. A date filter must
        # have a basis in passenger turns, not in that message or a past answer.
        passenger_text = "\n".join([q for q, _ in history] + [question])
        has_date_hint = re.search(
            r"\b(?:\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?|\d{4}-\d{2}-\d{2}|"
            r"(?:ngày|tháng|mùng|hôm|tuần|thứ)\s+(?:\d+|sau|tới|này|nay|hai|ba|tư|năm|sáu|bảy)|"
            r"mai|mốt|nay|tomorrow|today|chủ nhật)\b", passenger_text, re.I,
        )
        text = redact(question)

        def research_input():
            context = {"segments": list(segments), "bags": [b.name for b in session.pieces]}
            if recalled:
                context["passages"] = list(recalled)
                context = model_result(context, self.compact_results)
            if sources.archived:
                context["archived_refs"] = list(sources.archived)
            prompt = text
            if any(context.values()):
                prompt += "\n\nDữ liệu phiên: " + json.dumps(context, ensure_ascii=False)
            return prompt, context

        def commit(answer: Answer) -> Answer:
            session.pieces = tuple(turn.bags.values())
            # Some draft responses include raw provider markup in their text.
            previous = redact(answer.text.split("<｜DSML｜", 1)[0].rstrip())
            previous = REFERENCE_MARK.sub(lambda m: m[0] if m[1] in answer.citations else "", previous)
            session.history = (session.history + [(text, previous)])[-HISTORY_TURNS:]
            retained = image_turns[-HISTORY_TURNS:]
            session.image_history = retained if any(retained) else ()
            session.memory = sources.snapshot(answer.citations)
            return answer

        if self.pipeline == "parallel":
            flow = ParallelResearch(
                turn, self.model, history=history, text=text, has_date=bool(has_date_hint),
                images=image_turns if any(image_turns) else (),
                budget=self.max_requests, strict=self.strict, compact=self.compact_results,
                trace=self.trace, common=common, functions=declarations, focus=profile.focus,
            )
            return commit(flow.run())

        chat = self.model.start(
            selection_prompt, functions, history=history, **({"images": image_turns} if any(image_turns) else {}),
        )
        prompt, context = research_input()
        if self.trace:
            self.trace({"instructions": selection_prompt, "functions": functions})
        results = []
        research_results = []
        for count in range(1, self.max_requests + 1):
            # An update can add the first piece or remove the last one within this turn.
            last = count == self.max_requests or len(turn.actions) >= 16
            current = [] if last and not self.strict else active_functions()
            if current != functions:
                functions = current
                chat.set_functions(functions)
                if self.trace and (self.strict or not last):
                    self.trace({"functions": functions})
            choice: ToolChoice = "required" if self.strict else ("none" if last else "auto")
            if count > 1 and choice != "none" and (
                len(recalled) != len(context.get("passages", ()))
                or list(sources.archived) != context.get("archived_refs", [])
            ):
                prompt, context = research_input()
                chat.replace_question(prompt)
                if self.trace:
                    self.trace({"refreshed_context": context})
            question_input = prompt if count == 1 else None
            if choice == "none":
                if count > 1:
                    chat.reset_context(synthesis, history)
                    if self.trace:
                        self.trace({"instructions": synthesis, "functions": []})
                evidence = turn.answer_context(recalled, research_results, self.compact_results)
                if branches:
                    evidence["selected_branches"] = {"navigation_only": True, "branches": branches}
                question_input = text
                if evidence:
                    question_input += "\n\nDữ liệu phiên: " + json.dumps(evidence, ensure_ascii=False)
                visible = []
            else:
                visible = [model_result(r, self.compact_results) for r in results]
            if self.trace:
                self.trace(
                    {
                        "request": count,
                        "tool_choice": choice,
                        "input": (
                            {"question": text, "history": history, **context}
                            if count == 1 else results
                        ),
                        **(
                            {"model_input": {"question": question_input, "history": history}}
                            if choice == "none"
                            else {"model_input": visible} if visible != results else {}
                        ),
                    }
                )
            calls = chat.step(question_input, visible, tool_choice=choice)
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
            offered = sources.readable()
            for index, call in enumerate(calls):
                if not self.strict and (index >= 8 or len(turn.actions) >= 16):
                    results.append({"error": "Đã đủ số thao tác. Trả lời từ dữ liệu hiện có."})
                    continue
                if not available(call.name):
                    if self.strict:
                        raise ModelError("Model yêu cầu công cụ không khả dụng.")
                    results.append({"error": "Công cụ không khả dụng."})
                    continue
                if call.name == "read" and not any(
                    f["name"] == call.name for f in functions
                ):
                    results.append({"error": "Chỉ truyền danh sách refs đã nhận."})
                    continue
                turn.actions.append(call.name)
                try:
                    params = call.args
                    if call.name == "research" and not has_date_hint and "flight_date" in params:
                        params = {k: v for k, v in params.items() if k != "flight_date"}
                        if self.trace:
                            self.trace({"ignored_filter": "flight_date", "reason": "no_date_hint"})
                    tool = TOOLS[call.name]
                    if paired and call.name == "research":
                        tool = SelectBranches if topics else BranchSearch
                    args = tool.model_validate(params)
                    selection = None
                    if isinstance(args, BranchSearch):
                        if len({" ".join(q.casefold().split()).rstrip("?.! ") for q in args.queries}) != 2:
                            raise ValueError("Dùng hai câu khác nhau, một theo nhóm và một cho trường hợp cụ thể.")
                        if isinstance(args, SelectBranches):
                            if args.group:
                                validate_terms((args.group,))
                            options = self.search_options
                            hints = options.hints if options.doc2query and options.suggestions else 0
                            selection = selected_branches(topics, args.nodes, args.group, hints)
                        if self.trace:
                            self.trace({"stage": "single_plan", "questions": args.queries, **(selection or {})})
                    if isinstance(args, Finish):
                        if len(calls) != 1:
                            raise ValueError("Hãy xem kết quả công cụ rồi gọi finish riêng.")
                        return commit(turn.finish(args, count))
                    data = turn.execute(args, visible=offered)
                    if selection is not None:
                        data["research_hints"] = selection
                        branches.append({k: v for k, v in selection.items() if k in ("paths", "group")})
                    if (
                        isinstance(args, (Calculate, Query))
                        and args.guidance
                        and args.guidance not in turn.loaded_guidance
                    ):
                        # Keep guidance out of the stored calculation used for synthesis.
                        data = data.copy()
                        data["guidance"] = (
                            SKILLS.joinpath("guides", args.guidance + ".md")
                            .read_text(encoding="utf-8")
                            .strip()
                        )
                        turn.loaded_guidance.add(args.guidance)
                    results.append(to_jsonable_python(data))
                except ValidationError as exc:
                    if paired and call.name == "research" and any(e["loc"] == ("questions",) for e in exc.errors()):
                        results.append({"error": "Cần hai câu trong questions, theo nhóm rồi đến trường hợp cụ thể."})
                        continue
                    if call.name == "read":
                        results.append({"error": "Chỉ truyền danh sách refs đã nhận."})
                        continue
                    results.append(
                        {
                            "error": "Kiểm tra lại tham số",
                            "fields": [list(e["loc"]) for e in exc.errors()[:4]],
                        }
                    )
                except ValueError as exc:
                    results.append({"error": str(exc)})
            # Process the whole batch against the same numbering, then retire the
            # tree before the next provider request. Keep call IDs, signatures and images.
            if topics and branches:
                topics = ()
                declarations["research"] = profile.adapt(declaration("research", segments=segments, paired=True))
                chat.set_instructions(instructions)
                if self.trace:
                    self.trace({"instructions": instructions, "stage": "branches_selected", "branches": branches})
            if not self.strict:
                research_results.extend(results)
            elif count == self.max_requests - 1:
                for response in results:
                    response["next"] = "Lượt cuối. Hãy gọi finish với dữ liệu đã có."
        raise ModelError(
            f"Đã dừng ở giới hạn {self.max_requests} lượt. Chưa có câu trả lời hợp lệ."
        )
