"""A bounded tool conversation around the unmodified baggage specialist."""

import json
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib.resources import files
from threading import Lock
from time import monotonic

from flight_baggage_agent.application.orchestrators.baggage_agent import Answer, BaggageAgent, Session
from flight_baggage_agent.application.ports.agent import AgentModel, Call, InputImage
from flight_baggage_agent.application.ports.baggage import AGENT_ID, MAX_PATH, Capability
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.application.ports.partners import Partners, Reply, new_id
from flight_baggage_agent.application.queries.agent_sources import redact
from flight_baggage_agent.application.queries.assistant_services import Conversation, discover, fetch
from flight_baggage_agent.application.queries.assistant_skills import LOAD_SKILL, catalogue
from flight_baggage_agent.application.queries.assistant_tools import (
    CLARIFY, EXPERT, agent_question, declarations, evidence_error, missing_fare, unsupported_claim,
)

FAILURES = (ModelError, OSError, ValueError)
MAX_TOOL_ROUNDS = 4
MAX_PEERS = 4
MAX_CHECKS = 2
HISTORY_TURNS = 5
RETRY = "Mình chưa hoàn tất được yêu cầu. Bạn vui lòng thử lại nhé."
INSTRUCTIONS = files("flight_baggage_agent.application.skills").joinpath("assistant.md").read_text(
    encoding="utf-8"
)


def _excerpt(text):
    # Keep the end, where a natural reply often asks a follow-up question.
    return text if len(text) <= 2000 else text[:1399] + "…" + text[-600:]


@dataclass(frozen=True)
class Exchange:
    turn: int
    tool: str
    question: str
    text: str
    expires_at: datetime | None = None

    def visible(self, now, turn):
        return self.turn >= turn - HISTORY_TURNS and (self.expires_at is None or self.expires_at > now)

    def context(self):
        return dict(turn=self.turn, tool=self.tool, question=_excerpt(self.question), text=_excerpt(self.text))


@dataclass
class AssistantSession:
    core: Session = field(default_factory=Session)
    conversations: dict[str, Conversation] = field(default_factory=dict)
    exchanges: list[Exchange] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    revision: int = 0


@dataclass(frozen=True)
class AssistantReply:
    message: str
    answer: Answer | None = None
    facts: tuple[Reply, ...] = ()
    checks: tuple[Answer, ...] = ()
    clarification: str | None = None

    def render(self):
        return self.message


def utcnow():
    return datetime.now(timezone.utc)


def _snapshot(session):
    trip = session.trip.model_dump(mode="json", exclude_none=True, exclude_defaults=True,
                                   exclude={"segments": {"__all__": {"purchased_allowance"}}})
    return dict(trip=trip, pieces=[p.model_dump(mode="json", exclude_none=True) for p in session.pieces],
                history_turns=len(session.history))


def _verified(answer):
    if not answer.text.strip() or answer.kind == "draft" or (
        answer.kind == "policy" and not answer.citations
    ):
        raise ModelError("Chưa có kết quả kiểm tra đáng tin cậy.")
    return answer


class BaggageAssistant:
    def __init__(self, core: BaggageAgent, planner: AgentModel, partners: Partners | None = None, *,
                 clock=utcnow, observe=None, timeout=300, max_tool_rounds=MAX_TOOL_ROUNDS,
                 max_recoveries=1):
        if not core.strict:
            raise ValueError("Baggage Assistant yêu cầu Baggage Agent bật chế độ strict.")
        self.core, self.planner, self.partners = core, planner, partners
        self.clock, self.observe, self.timeout = clock, observe, timeout
        if max_tool_rounds < 1 or max_recoveries < 0:
            raise ValueError("Cần ít nhất một lượt dùng công cụ và số lượt phục hồi không âm.")
        self.max_tool_rounds = max_tool_rounds
        self.max_recoveries = max_recoveries
        self._lock = Lock()

    def commit_consultation(self, state: AssistantSession, work: AssistantSession) -> None:
        """Publish only a complete, validated response to the original caller session."""
        with self._lock:
            if state.revision + 1 != work.revision:
                raise ValueError("Phiên vừa thay đổi.")
            state.__dict__.update(vars(work))

    def check(self, question, state, *, images=(), capability=Capability.AGENT) -> Answer:
        """Inbound provider path. No assistant, discovery or fan-out."""
        with self._lock:
            revision, session = state.revision, deepcopy(state.core)
            if state.history and not session.image_history:
                session.history = [(h["user"], h["response"]) for h in state.history]
        answer = _verified(self.core.ask(question, session, images=images, capability=capability))
        if unsupported_claim(answer):
            raise ModelError("Chưa có căn cứ xác nhận quy định.")
        with self._lock:
            if state.revision != revision:
                raise ValueError("Phiên vừa thay đổi.")
            state.core, state.revision = session, revision + 1
            state.history.append(dict(turn=state.revision, user=redact(question),
                                      response=_excerpt(redact(answer.text))))
            state.history = state.history[-HISTORY_TURNS:]
        return answer

    def ask(self, question: str, state: AssistantSession, *,
            images: tuple[InputImage, ...] = ()) -> AssistantReply:
        return self._ask(question, state, images, inbound=False, via=(AGENT_ID,))

    def advise(self, question: str, state: AssistantSession, *, via, trace_id) -> AssistantReply:
        """Use the same planner, excluding agents already on this request path."""
        return self._ask(question, state, (), inbound=True, via=via, trace_id=trace_id)

    def _ask(self, question, state, images, *, inbound, via=(), trace_id=None):
        if not question.strip() or len(question) > 12000:
            raise ValueError("Câu hỏi cần từ 1 đến 12000 ký tự.")
        with self._lock:
            work = deepcopy(state)
        turn = _Turn(self, work, question, images, inbound=inbound, via=via, trace_id=trace_id)
        reply = turn.run()
        if not turn.completed:
            return reply
        with self._lock:
            if work.revision != state.revision:
                return AssistantReply("Phiên vừa thay đổi. Bạn gửi lại yêu cầu giúp mình nhé.")
            work.revision += 1
            work.history.append(dict(turn=work.revision, user=redact(question),
                                     response=_excerpt(redact(reply.message))))
            work.history = work.history[-HISTORY_TURNS:]
            now = self.clock()
            work.exchanges = [e for e in work.exchanges if e.visible(now, work.revision + 1)][-10:]
            work.conversations = {
                key: thread for key, thread in work.conversations.items()
                if max(thread.last_turn.values(), default=-1) > work.revision - HISTORY_TURNS
            }
            state.__dict__.update(vars(work))
        return reply


class _Turn:
    def __init__(self, agent, state, question, images, *, inbound=False, via=(), trace_id=None):
        self.inbound = inbound
        self.agent, self.state, self.question = agent, state, question
        self.number = state.revision + 1
        self.images = images
        self.via = via
        self.trace_id = trace_id or new_id()
        self.loaded = set()
        self.observations = []
        self.answers: list[Answer] = []
        self.facts: list[Reply] = []
        self.checked = set()
        self.requests = set()
        self.deadline = monotonic() + agent.timeout
        self.completed = False
        self.step = 0

    def _emit(self, event, **data):
        # Opt-in only for synthetic demos. Never serialize images or provider messages.
        if self.agent.observe:
            self.agent.observe(dict(step=self.step, event=event, **data))

    def _input(self, feedback=None):
        state = self.state
        now = self.agent.clock()
        previous = [e.context() for e in state.exchanges if e.turn < self.number and e.visible(now, self.number)]
        payload = dict(today=now.date().isoformat(), turn=self.number, question=redact(self.question),
                       image_count=len(self.images), main=_snapshot(state.core),
                       exchanges=previous)
        if feedback:
            payload.update(feedback=feedback, previous_results=self.observations)
        return json.dumps(payload, ensure_ascii=False)

    def _live(self):
        if (self.agent.partners is None or len(self.via) >= MAX_PATH
                or len(self.requests) >= MAX_PEERS):
            return {}
        return discover(self.agent.partners, self.agent.clock(), via=self.via)

    def _tools(self):
        self.available = self._live()
        return declarations(self.available, specialist=len(self.checked) < MAX_CHECKS,
                            loaded=self.loaded, inbound=self.inbound)

    def _load_skill(self, args):
        name = args.get("name")
        if set(args) != {"name"} or not isinstance(name, str) or name in self.loaded:
            raise ValueError
        if name not in catalogue(self.available):
            raise ValueError
        # A provider may have disappeared while the model was making its decision.
        skill = catalogue(self._live()).get(name)
        if not skill:
            return {"error": "Hướng dẫn này hiện không khả dụng."}
        self.loaded.add(name)
        return {"name": name, "content": skill.content}

    def _execute(self, call, names):
        try:
            if call.name not in names:
                raise ValueError
            if monotonic() >= self.deadline:
                raise TimeoutError
            if call.name == LOAD_SKILL:
                return self._load_skill(call.args)
            question = agent_question(call.args, external=call.name != EXPERT)
            if call.name == EXPERT:
                return self._expert(question)
            if call.name == CLARIFY:
                raise ValueError
            return self._partner(call.name, question)
        except ValueError:
            return {"error": "Tham số, dữ kiện hoặc công cụ không hợp lệ."}
        except (ModelError, OSError):
            return {"error": "Không lấy được kết quả."}

    def _remember(self, tool, question, text, expires_at=None):
        self.state.exchanges.append(Exchange(self.number, tool, question, redact(text), expires_at))
        return {"text": text}

    def run(self):
        chat, feedback, results = None, None, []
        history = tuple((h["user"], h["response"]) for h in self.state.history)
        instructions = INSTRUCTIONS
        if self.inbound:
            instructions += (
                "\nKhi cần làm rõ, gọi riêng ask_for_details với một câu hỏi. "
                "Chỉ gửi đối tác dữ kiện cần thiết, không gửi thông tin định danh. "
                "Dùng phản hồi làm bối cảnh. Kết luận vận chuyển cần căn cứ từ chuyên gia nội bộ."
            )
        tool_rounds = recoveries = 0
        # A round is spent only when tools are selected. After the last round
        # there is still a text-only decision, with its own retry allowance.
        while monotonic() < self.deadline:
            self.step += 1
            tools = self._tools() if tool_rounds < self.agent.max_tool_rounds else []
            names = [tool["name"] for tool in tools]
            try:
                prompt = None
                if chat is None:
                    chat = self.agent.planner.start(instructions, tools, history=history)
                    prompt, results = self._input(feedback), []
                else:
                    chat.set_functions(tools)
                calls = chat.step(prompt, results, tool_choice="auto" if tools else "none")
            except FAILURES as exc:
                self._emit("failure", error=type(exc).__name__)
                feedback = "Lần trả lời trước bị gián đoạn."
            else:
                clarification = None
                if (CLARIFY in names and isinstance(calls, list) and len(calls) == 1
                        and isinstance(calls[0], Call) and calls[0].name == CLARIFY
                        and isinstance(calls[0].args, dict)):
                    try:
                        clarification = agent_question(calls[0].args, external=True)
                        calls = clarification
                    except ValueError:
                        calls = []
                if isinstance(calls, str):
                    feedback = (evidence_error(calls, self.answers) if calls.strip()
                                else "Cần phản hồi cho khách.")
                    if not feedback:
                        self._emit("final", tools=names, text=calls)
                        self.completed = True
                        return AssistantReply(calls, self.answers[-1] if self.answers else None,
                                              tuple(self.facts), tuple(self.answers), clarification)
                elif (not tools or not isinstance(calls, list) or not 1 <= len(calls) <= 6
                      or not all(isinstance(c, Call) and isinstance(c.args, dict) for c in calls)):
                    feedback = "Cần phản hồi hợp lệ."
                else:
                    feedback = None
                if feedback:
                    self._emit("validation", error=feedback)
            if feedback:
                if recoveries >= self.agent.max_recoveries:
                    break
                recoveries += 1
                chat = None
                continue
            tool_rounds += 1
            self._emit("decision", tools=names, calls=[dict(name=c.name, args=c.args) for c in calls])
            results = []
            for call in calls:
                result = self._execute(call, names)
                self._emit("observation", tool=call.name, value=result)
                observation = dict(tool=call.name, result=result)
                if "text" in result:
                    observation["question"] = call.args["question"]
                self.observations.append(observation)
                results.append(result)
        # Never turn a tool response into the passenger's reply on behalf of the model.
        if self.inbound:
            raise ModelError("Không hoàn tất được tư vấn.")
        self.completed = bool(self.answers or self.facts)
        self._emit("failure", error="no_final_reply")
        return AssistantReply(RETRY, self.answers[-1] if self.answers else None, tuple(self.facts))

    def _partner(self, service, question):
        key = (service, question.strip().casefold())
        if key in self.requests or len(self.requests) >= MAX_PEERS:
            raise ValueError
        self.requests.add(key)

        def record(endpoint, request, accepted):
            self._emit("partner", to=endpoint.agent_id, capability=endpoint.capability,
                       sent=request.model_dump(mode="json", exclude_none=True),
                       received=accepted.model_dump(mode="json", exclude_none=True) if accepted else None)

        reply = fetch(self.agent.partners, service, question, self.available[service], self.agent.clock,
                      conversations=self.state.conversations, trace_id=self.trace_id,
                      turn=self.number, observe=record, via=self.via)
        if reply is None:
            return {"error": "Không có kết quả dùng được cho yêu cầu này."}
        self.facts.append(reply)
        return self._remember(service, question, reply.text, reply.expires_at)

    def _expert(self, question):
        state = self.state
        key = question.strip().casefold()
        if key in self.checked or len(self.checked) >= MAX_CHECKS:
            raise ValueError
        original = question.strip() == redact(self.question).strip()
        if not original:
            if redact(question) != question:
                raise ValueError
            evidence = [self.question, *(turn["user"] for turn in state.history)]
            evidence.extend("hạng " + leg.cabin_class for leg in state.core.trip.segments if leg.cabin_class)
            if missing_fare(question, "\n".join(evidence)):
                return {"error": "Khách chưa xác nhận hạng vé này."}

        self.checked.add(key)
        session = deepcopy(state.core)
        sent = dict(question=question, images=len(self.images), session=_snapshot(session))
        mode = "original" if original else "consult"
        try:
            answer = _verified(self.agent.core.ask(question, session, images=self.images))
        except FAILURES as exc:
            self._emit("expert", mode=mode, sent=sent, received=None, error=type(exc).__name__,
                       reason=redact(str(exc))[:250] if type(exc) in (ValueError, ModelError) else "")
            raise ModelError("Chuyên gia chưa có kết quả.") from exc
        self._emit("expert", mode=mode, sent=sent, after=_snapshot(session),
                   received=dict(kind=answer.kind, render=answer.render(),
                                 requests=answer.requests, actions=answer.actions))
        if unsupported_claim(answer):
            return {"error": "Chưa đủ căn cứ để xác nhận điều kiện vận chuyển."}
        # A model-authored subquestion is not authority to change the customer's bags.
        if not original and session.pieces != state.core.pieces:
            return {"error": "Kiện chưa được cập nhật. Cần chuyển nguyên văn yêu cầu sửa kiện của khách."}
        state.core = session
        self.answers.append(answer)
        return self._remember(EXPERT, question, answer.render())
