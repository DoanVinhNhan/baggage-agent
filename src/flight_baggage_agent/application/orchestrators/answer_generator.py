"""Read retrieved passages once. Python owns source links and the final decision state."""

from dataclasses import dataclass
from typing import Literal

from pydantic import Field, ValidationError

from flight_baggage_agent.application.orchestrators.retrieval_executor import RetrievalResult
from flight_baggage_agent.application.ports.language_model import (
    InvalidExtraction,
    LanguageModel,
    ModelError,
)
from flight_baggage_agent.application.queries.answer_context import (
    AnswerContext,
    build_answer_context,
)
from flight_baggage_agent.application.skills import answer_instructions
from flight_baggage_agent.domain.decisions.finding import Condition, EvidenceConflict
from flight_baggage_agent.domain.decisions.follow_up import FollowUpQuestion, MissingInformation
from flight_baggage_agent.domain.decisions.result import (
    AgentOutput,
    BaggageResult,
    CheckResult,
    ItemResult,
)
from flight_baggage_agent.domain.models.base import DomainModel, Text
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.retrieval import EvidenceNeed, RetrievalPlan


class FindingDraft(DomainModel):
    need_id: Text
    ref: Text
    quote: Text = Field(max_length=500)
    explanation: Text = Field(max_length=800)
    status: Literal[
        "allowed", "prohibited", "conditional", "airline_approval_required", "reference", "conflict"
    ]
    check: Literal["general", "weight", "dimensions"] = "general"


class AnswerDraft(DomainModel):
    findings: tuple[FindingDraft, ...] = Field(max_length=80)
    question: str = Field(max_length=320)
    question_need_id: str
    missing_field: str = Field(max_length=80)


def answer_schema() -> dict:
    """One flat array with unbounded grammar. Validate lengths after generation."""
    fields = FindingDraft.model_json_schema()["properties"]
    props = {
        k: {"type": "string", **({"enum": v["enum"]} if "enum" in v else {})}
        for k, v in fields.items()
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": list(AnswerDraft.model_fields),
        "properties": {
            "findings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": props,
                    "required": list(props),
                },
            },
            "question": {"type": "string"},
            "question_need_id": {"type": "string"},
            "missing_field": {"type": "string"},
        },
    }


@dataclass(frozen=True)
class Citation:
    need: EvidenceNeed
    source: Evidence
    finding: FindingDraft


@dataclass(frozen=True)
class BaggageAnswer:
    output: AgentOutput
    citations: tuple[Citation, ...] = ()
    truncated: bool = False


def _review(plan: RetrievalPlan, reason: str) -> BaggageAnswer:
    return BaggageAnswer(
        AgentOutput(
            normalized_input=plan.normalized_input,
            processing_status="needs_review",
            overall_decision=CheckResult(status="manual_review", reason=reason),
        )
    )


def _plain(text: str) -> bool:
    # Only application-owned links and reference numbers may appear in the response.
    return all(ch.isprintable() for ch in text) and not any(
        token in text.lower() for token in ("http:", "https:", "www.", "[", "]", "://")
    )


def _resolve(draft: AnswerDraft, plan: RetrievalPlan, data: AnswerContext) -> tuple[Citation, ...]:
    needs = {n.need_id: n for n in plan.needs}
    citations = []
    for row in draft.findings:
        if row.ref not in data.refs.get(row.need_id, set()):
            raise ValueError("unknown or misattributed evidence")
        e = data.sources[row.ref]
        quote = " ".join(row.quote.split())
        if (
            len(quote) < 5
            or quote not in " ".join(e.excerpt.split())
            or not _plain(row.explanation)
        ):
            raise ValueError("unsupported source text")
        if (
            row.status not in ("reference", "conflict")
            and row.ref not in data.decisive[row.need_id]
        ):
            raise ValueError("not decisive for this scope")
        n = needs[row.need_id]
        if row.check != "general" and not n.baggage_id:
            raise ValueError("piece check requires a piece")
        citations.append(Citation(n, e, row))
    return tuple(citations)


def _check(citations: list[Citation]) -> CheckResult:
    if not citations:
        raise ValueError("missing subject evidence")
    priority = ("prohibited", "airline_approval_required", "conditional", "allowed")
    status = next(s for s in priority if any(c.finding.status == s for c in citations))
    return CheckResult(
        status=status,
        reason=" ".join(dict.fromkeys(c.finding.explanation for c in citations)),
        evidence_ids=tuple(dict.fromkeys(c.source.evidence_id for c in citations)),
        conditions=tuple(
            Condition(
                requirement=c.finding.explanation,
                reason=c.finding.quote,
                evidence_ids=(c.source.evidence_id,),
                item_id=c.need.item_id,
                baggage_id=c.need.baggage_id,
                segment_id=c.need.segment_id,
            )
            for c in citations
            if c.finding.status == "conditional"
        ),
    )


def _complete(
    plan: RetrievalPlan, citations: tuple[Citation, ...], sources: tuple[Evidence, ...]
) -> AgentOutput:
    context = plan.normalized_input
    rows = list(citations)
    items = tuple(
        ItemResult(
            item_id=i.item_id,
            **_check([r for r in rows if r.need.item_id == i.item_id]).model_dump(),
        )
        for i in context.items
    )
    bags = []
    if context.intent.whole_baggage:
        if not context.baggage or not context.baggage.pieces or not context.baggage.pieces_complete:
            raise ValueError("unknown inventory")
        allowance = [r for r in rows if r.need.purpose == "allowance"]
        if not allowance:
            raise ValueError("missing allowance")
        for piece in context.baggage.pieces:
            linked = [r for r in rows if r.need.baggage_id == piece.baggage_id]
            safety = [r for r in rows if r.need.item_id in piece.item_ids]
            weight = [r for r in linked if r.finding.check == "weight"]
            dimensions = [r for r in linked if r.finding.check == "dimensions"]
            if not (
                piece.contents_complete
                and weight
                and dimensions
                and safety
                and piece.weight_kg.value is not None
                and piece.dimensions
                and (
                    piece.dimensions.linear_cm.value is not None
                    or all(
                        x.value is not None
                        for x in (
                            piece.dimensions.length_cm,
                            piece.dimensions.width_cm,
                            piece.dimensions.height_cm,
                        )
                    )
                )
            ):
                raise ValueError("missing piece checks")
            bags.append(
                BaggageResult(
                    baggage_id=piece.baggage_id,
                    **_check(linked + safety + allowance).model_dump(),
                    item_safety=_check(safety),
                    weight=_check(weight),
                    dimensions=_check(dimensions),
                    allowance=_check(allowance),
                )
            )
    return AgentOutput(
        normalized_input=context,
        processing_status="completed",
        overall_decision=_check(rows),
        item_results=items,
        baggage_results=tuple(bags),
        evidence=sources,
    )


def _assemble(plan: RetrievalPlan, draft: AnswerDraft, data: AnswerContext) -> BaggageAnswer:
    citations = _resolve(draft, plan, data)
    sources = tuple(
        {
            c.source.evidence_id: c.source.model_copy(update={"need_id": None, "segment_id": None})
            for c in citations
        }.values()
    )
    # A disagreement for one need is not a prohibition for the entire journey.
    by_need: dict[tuple[str, str], list[Citation]] = {}
    for citation in citations:
        key = (citation.need.need_id, citation.finding.check)
        by_need.setdefault(key, []).append(citation)
    disputed = [c for c in citations if c.finding.status == "conflict"]
    for group in by_need.values():
        statuses = {c.finding.status for c in group}
        if "allowed" in statuses and "prohibited" in statuses:
            disputed.extend(group)
    conflicts = tuple(dict.fromkeys(c.source.evidence_id for c in disputed))
    needs = {n.need_id: n for n in plan.needs}
    common = {"normalized_input": plan.normalized_input, "evidence": sources}
    if conflicts:
        reason = "Các đoạn tài liệu có nội dung mâu thuẫn. Cần xác nhận với đơn vị có thẩm quyền."
        output = AgentOutput(
            **common,
            processing_status="needs_review",
            overall_decision=CheckResult(
                status="manual_review", reason=reason, evidence_ids=conflicts
            ),
            conflicts=(EvidenceConflict(reason=reason, evidence_ids=conflicts),),
        )
    elif draft.question or draft.question_need_id or draft.missing_field:
        n = needs.get(draft.question_need_id)
        if (
            not n
            or not draft.missing_field
            or not _plain(draft.question)
            or not draft.question.endswith("?")
            or draft.question.count("?") != 1
        ):
            raise ValueError("invalid follow-up")
        reason = "Cần thêm thông tin để đối chiếu đúng quy định."
        missing = MissingInformation(
            item_id=n.item_id,
            baggage_id=n.baggage_id,
            segment_id=n.segment_id,
            attribute_name=draft.missing_field,
            reason=reason,
        )
        output = AgentOutput(
            **common,
            processing_status="needs_information",
            overall_decision=CheckResult(status="insufficient_information", reason=reason),
            missing_information=(missing,),
            next_question=FollowUpQuestion(
                **missing.model_dump(), question_id="follow-up-1", question=draft.question
            ),
        )
    else:
        reason = "Các đoạn tìm được chưa đủ để xác nhận. Bạn nên kiểm tra lại với hãng khai thác."
        if data.truncated:
            reason = "Chưa kiểm tra hết các đoạn liên quan. Cần đối chiếu thêm trước khi kết luận."
        elif any(c.finding.status == "reference" for c in citations):
            reason = "Thông tin dưới đây chỉ để tham khảo. Cần xác nhận lại trước khi bay."
        elif citations and {c.need.need_id for c in citations} == set(needs):
            try:
                return BaggageAnswer(_complete(plan, citations, sources), citations)
            except ValueError:
                reason = "Chưa đủ căn cứ để xác nhận toàn bộ yêu cầu."
        output = AgentOutput(
            **common,
            processing_status="needs_review",
            overall_decision=CheckResult(
                status="manual_review",
                reason=reason,
                evidence_ids=tuple(s.evidence_id for s in sources),
            ),
        )
    return BaggageAnswer(output, citations, data.truncated)


class AnswerGenerator:
    def __init__(self, model: LanguageModel):
        self.model = model
        self.instructions = answer_instructions()
        self.schema = answer_schema()

    def answer(self, result: RetrievalResult) -> BaggageAnswer:
        data = build_answer_context(result)
        if not data.sources:
            return _review(
                result.plan,
                "Chưa tìm thấy đoạn tài liệu phù hợp để xác nhận. Bạn nên hỏi hãng khai thác.",
            )
        try:
            raw = self.model.generate(
                instructions=self.instructions, message=data.message, schema=self.schema
            )
        except ModelError as exc:
            raise ModelError(f"Lỗi model trả lời. {exc}") from None
        try:
            draft = AnswerDraft.model_validate_json(raw)
        except ValidationError:
            raise InvalidExtraction("Model trả lời gửi dữ liệu không đúng cấu trúc.") from None
        try:
            return _assemble(result.plan, draft, data)
        except ValueError:
            return _review(
                result.plan,
                "Không xác minh được căn cứ của câu trả lời. Bạn nên kiểm tra với hãng khai thác.",
            )
