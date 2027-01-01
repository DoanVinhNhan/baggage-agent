"""Build model 3 independently and render only application-checked references."""

from flight_baggage_agent.application.orchestrators.answer_generator import (
    AnswerGenerator,
    BaggageAnswer,
)
from flight_baggage_agent.application.ports.language_model import LanguageModel
from flight_baggage_agent.domain.decisions.status import DecisionStatus
from flight_baggage_agent.infrastructure.llm.gemini import GeminiLanguageModel


def build_answer_generator(*, model: LanguageModel | None = None) -> AnswerGenerator:
    return AnswerGenerator(model if model is not None else GeminiLanguageModel.for_answers())


_LABELS = {
    DecisionStatus.ALLOWED: "Được phép",
    DecisionStatus.PROHIBITED: "Không được phép",
    DecisionStatus.CONDITIONAL: "Được phép khi đáp ứng điều kiện",
    DecisionStatus.AIRLINE_APPROVAL_REQUIRED: "Cần hãng chấp thuận",
    DecisionStatus.INSUFFICIENT_INFORMATION: "Cần thêm thông tin",
    DecisionStatus.MANUAL_REVIEW: "Chưa thể kết luận",
}


def render_answer(answer: BaggageAnswer) -> str:
    output = answer.output
    context = output.normalized_input
    kind = "xách tay" if context.intent.baggage_type == "cabin" else "ký gửi"
    subject = (
        "Toàn bộ hành lý"
        if context.intent.whole_baggage
        else ", ".join(i.normalized_name for i in context.items)
    )
    lines = [f"{_LABELS[output.overall_decision.status]} · {subject} · {kind}"]
    if context.effective_trip:
        for leg in context.effective_trip.segments:
            route = " → ".join(
                (p.airport or p.country or "?") if p else "?" for p in (leg.origin, leg.destination)
            )
            lines.append(
                " · ".join(
                    s for s in (route, leg.operating_carrier, str(leg.departure_date or "")) if s
                )
            )
    if output.processing_status == "needs_review":
        lines.append(output.overall_decision.reason)
    if answer.truncated and output.processing_status != "needs_review":
        lines.append("Mới xem xét một phần các đoạn tìm được.")
    if any(
        c.source.verification_status != "verified" or c.source.review_overdue
        for c in answer.citations
    ):
        lines.append("Nguồn còn chờ xác minh hoặc cập nhật.")
    refs = {}
    for citation in answer.citations:
        e = citation.source
        index = refs.setdefault(e.evidence_id, len(refs) + 1)
        line = f"{citation.finding.explanation} [{index}]"
        if line not in lines:
            lines.append(line)
    if output.next_question:
        lines.extend(["", output.next_question.question])
    if refs:
        lines.extend(["", "Nguồn đối chiếu"])
        for e in output.evidence:
            lines.append(f"[{refs[e.evidence_id]}] {e.title} · {e.locator} · Phiên bản {e.version}")
            if e.url:
                lines.append(str(e.url))
    return "\n".join(lines)
