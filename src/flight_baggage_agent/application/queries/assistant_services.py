"""Resolve available tools and keep the conversation with each provider separate."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from flight_baggage_agent.application.ports.baggage import AGENT_ID
from flight_baggage_agent.application.ports.partners import (
    Endpoint, Partners, Reply, Request, Service, new_id,
)
from flight_baggage_agent.application.queries.agent_sources import redact


@dataclass(frozen=True)
class Spec:
    capabilities: tuple[str, ...]
    purpose: str


SERVICES: dict[Service, Spec] = {
    "weather": Spec(("forecast", "rainfall_risk"),
                    "Cung cấp dự báo thời tiết theo địa điểm và thời gian."),
    "travel": Spec(("destination_info", "build_itinerary", "travel_plan", "plan_trip"),
                   "Cung cấp thông tin điểm đến, hoạt động và gợi ý lịch trình du lịch."),
    "food": Spec(("food_recommendation", "suggest_dish"),
                 "Gợi ý đặc sản địa phương để mang về làm quà."),
    "news": Spec(("news_search",), "Tìm tin tức và thông báo mới theo chủ đề."),
}


def discover(partners: Partners, now: datetime, *, via=()) -> dict[Service, list[Endpoint]]:
    try:
        live = {h.endpoint for h in partners.health()
                if h.ready(now) and h.endpoint.agent_id not in via and h.endpoint.agent_id != AGENT_ID}
    except (OSError, ValueError):
        return {}
    available = {}
    for key, spec in SERVICES.items():
        options = sorted((e for e in live if e.capability in spec.capabilities),
                         key=lambda e: (spec.capabilities.index(e.capability), e.agent_id))
        if options:
            available[key] = options
    return available


@dataclass
class Conversation:
    conversation_id: str = field(default_factory=new_id)
    last_reply: str | None = None
    last_turn: dict[Service, int] = field(default_factory=dict)


def fetch(partners: Partners, service: Service, question: str, offered: list[Endpoint],
          clock: Callable[[], datetime], *, conversations: dict[str, Conversation],
          trace_id: str, turn: int, observe=None, via=()) -> Reply | None:
    # Prefer the last participant in this service. Keep conversation IDs private to each peer.
    def last_used(endpoint):
        thread = conversations.get(endpoint.agent_id)
        return thread.last_turn.get(service, -1) if thread else -1

    for endpoint in sorted(offered, key=last_used, reverse=True):
        if endpoint not in discover(partners, clock(), via=via).get(service, []):
            continue
        thread = conversations.get(endpoint.agent_id) or Conversation()
        request = Request(service=service, via=via, question=question, conversation_id=thread.conversation_id,
                          trace_id=trace_id, timestamp=clock(), reply_to=thread.last_reply)
        accepted = None
        try:
            reply = partners.query(endpoint, request)
            if (not isinstance(reply, Reply) or reply.version != request.version or reply.endpoint != endpoint
                    or reply.conversation_id != request.conversation_id
                    or reply.trace_id != trace_id or reply.reply_to != request.message_id
                    or reply.message_id in (request.message_id, request.reply_to)
                    or not reply.text.strip()
                    or (reply.expires_at is not None and reply.expires_at <= clock())):
                continue
            thread.last_reply = reply.message_id
            thread.last_turn[service] = turn
            conversations[endpoint.agent_id] = thread
            accepted = reply.model_copy(update={"text": redact(reply.text)})
            return accepted
        except (OSError, ValueError):
            continue
        finally:
            if observe:
                observe(endpoint, request, accepted)
    return None
