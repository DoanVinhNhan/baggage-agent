"""Composition root for a console session. No history or traces persisted by default."""

import json
import os
import sys
from time import monotonic

from pydantic import ValidationError

from flight_baggage_agent.application.orchestrators.baggage_agent import (
    BaggageAgent,
    Session,
)
from flight_baggage_agent.application.queries.agent_sources import redact
from flight_baggage_agent.domain.models.trip import Trip
from flight_baggage_agent.infrastructure.llm.agent import GeminiAgentModel
from flight_baggage_agent.infrastructure.llm.official_search import OfficialSearch


def trace(event):
    line = json.dumps(event, ensure_ascii=False)
    for env in ("GEMINI_API_KEY", "BRAVE_SEARCH_API_KEY"):
        if key := os.getenv(env):
            line = line.replace(key, "…")
    print(redact(line), file=sys.stderr)


def run_agent(args, adapter, questions):
    model = GeminiAgentModel.from_env()
    web = None
    if args.web:
        key = os.getenv("BRAVE_SEARCH_API_KEY")
        if not key:
            raise ValueError("Cần BRAVE_SEARCH_API_KEY để dùng --web.")
        web = OfficialSearch(key)
    try:
        trip = Trip.model_validate_json(args.flight.read_bytes()) if args.flight else Trip()
    except ValidationError:
        raise ValueError("Tệp hành trình không hợp lệ. Kiểm tra định dạng Trip.") from None
    agent = BaggageAgent(
        model,
        adapter,
        top_k=args.top_k,
        max_requests=args.max_requests,
        web=web,
        trace=trace if args.trace else None,
    )
    shared = Session(trip=trip) if args.chat else None

    def ask(question):
        started = monotonic()
        tokens = model.total_tokens
        encoder = adapter.retriever.query_encoder
        before = getattr(encoder, "requests_sent", 0)
        answer = agent.ask(question, shared or Session(trip=trip))
        if any(s["mode"] == "bm25_fallback" for s in answer.searches):
            print("Một số truy vấn chỉ dùng BM25 vì không lấy được embedding.", file=sys.stderr)
        print(answer.render())
        if args.trace:
            trace(
                {
                    "model": model.model,
                    "generation_requests": answer.requests,
                    "tokens": model.total_tokens - tokens,
                    "embedding_requests": getattr(encoder, "requests_sent", 0) - before,
                    "searches": answer.searches,
                    "seconds": round(monotonic() - started, 2),
                }
            )

    for text in questions:
        ask(text)
    while args.chat:
        try:
            text = input("Bạn › ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text in ("/exit", "/quit"):
            break
        if text == "/reset":
            shared = Session(trip=trip)
            print("Đã bắt đầu phiên mới.")
        elif text:
            ask(text)
