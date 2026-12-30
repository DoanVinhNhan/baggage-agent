"""Map one authenticated v1 payload to one consultation in a caller-owned session."""

from copy import deepcopy

from flight_baggage_agent.application.orchestrators.baggage_assistant import (
    AssistantSession, BaggageAssistant,
)
from flight_baggage_agent.application.orchestrators.baggage_services import consult
from flight_baggage_agent.interfaces.contracts.v1 import (
    CONTRACT_VERSION, AnswerPayload, ClarificationPayload, Contributor, ErrorPayload, Source, parse_request,
)


def answer_request(assistant: BaggageAssistant, payload: dict, *, sender: str, trace_id: str,
                   session: AssistantSession) -> dict:
    """The worker owns correlation, session lookup, retries and ACK."""
    parsed = parse_request(payload, sender)
    if isinstance(parsed, ErrorPayload):
        return parsed.model_dump(mode="json")
    request, via = parsed
    work = deepcopy(session)
    result = consult(assistant, work, request.capability, request.question,
                     request.context, via=via, trace_id=trace_id)
    sources = [
        Source(label=label, title=c.title, locator=c.locator, version=c.version,
               url=c.url, advisory=c.advisory)
        for label, c in result.citations.items()
    ]
    contributors = [Contributor(agent_id=key, capability=service)
                    for key, service in result.contributors]
    fields = dict(contract_version=CONTRACT_VERSION, mock=result.simulated,
                  capability=request.capability, answer=result.text,
                  sources=sources, contributors=contributors)
    if result.clarification:
        body = ClarificationPayload(**fields, status="needs_information", next_question=result.clarification)
    else:
        body = AnswerPayload(**fields, status="insufficient_information" if result.insufficient else "ok")
    assistant.commit_consultation(session, work)
    return body.model_dump(mode="json")
