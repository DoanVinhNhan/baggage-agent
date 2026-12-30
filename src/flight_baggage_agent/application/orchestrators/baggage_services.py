"""Inbound consultations. Only the caller's conversation is in scope."""

from dataclasses import dataclass

from flight_baggage_agent.application.orchestrators.baggage_assistant import (
    AssistantSession, BaggageAssistant,
)
from flight_baggage_agent.application.ports.baggage import CONTEXT_PREFIX, Capability
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.application.queries.agent_sources import Citation, redact


@dataclass(frozen=True)
class Consultation:
    text: str
    citations: dict[str, Citation]
    clarification: str | None = None
    insufficient: bool = False
    contributors: tuple[tuple[str, str], ...] = ()
    simulated: bool = False


def format_question(question: str, context: str | None) -> str:
    prompt = redact(question)
    if context:
        prompt += CONTEXT_PREFIX + redact(context)
    return prompt


def consult(assistant: BaggageAssistant, session: AssistantSession, capability: Capability,
            question: str, context: str | None, *, via, trace_id) -> Consultation:
    """Preserve mixed questions. Capability sets the focus, never the verdict."""
    prompt = format_question(question, context)
    follow_up = None
    contributors = ()
    simulated = False
    if capability is Capability.PACKING:
        reply = assistant.advise(prompt, session, via=via, trace_id=trace_id)
        simulated = any(fact.simulated for fact in reply.facts)
        contributors = tuple(dict.fromkeys(
            (fact.endpoint.agent_id, fact.endpoint.capability) for fact in reply.facts
        ))
        text, checks, follow_up = reply.message, reply.checks, reply.clarification
    else:
        focus = (
            "Đối chiếu hạn mức theo vé và chặng. Tách phép tính theo số liệu đã cho "
            "khỏi hạn mức do hãng quy định. Không suy ra hạng vé."
            if capability is Capability.ALLOWANCE else
            "Kiểm tra từng vật hoặc cả kiện. Khi cần, so sánh xách tay và ký gửi theo từng chặng."
        )
        answer = assistant.check(prompt, session, focus=focus)
        text, checks = answer.text, (answer,)

    citations = {}
    for check in checks:
        for label, source in check.citations.items():
            prior = citations.get(label)
            if prior and (prior.source_id, prior.version, prior.url) != (
                source.source_id, source.version, source.url
            ):
                raise ModelError("Nguồn không nhất quán trong lượt.")
            citations[label] = source
    last = checks[-1] if checks else None
    if not follow_up and last and last.kind == "clarify":
        follow_up = last.text
    return Consultation(redact(text), citations, redact(follow_up) if follow_up else None,
                        bool(last and last.kind == "insufficient"), contributors, simulated)
