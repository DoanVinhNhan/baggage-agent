"""Composition root for a console session. No history or traces persisted by default."""

import argparse
import json
import os
import re
import sys
from time import monotonic

from pydantic import ValidationError

from flight_baggage_agent.application.orchestrators.baggage_agent import (
    DEFAULT_SEARCH_TOOL,
    BaggageAgent,
    Session,
)
from flight_baggage_agent.application.ports.retriever import SearchOptions
from flight_baggage_agent.application.queries.agent_sources import redact
from flight_baggage_agent.domain.models.trip import Trip
from flight_baggage_agent.infrastructure.llm.agent import GeminiAgentModel
from flight_baggage_agent.infrastructure.llm.official_search import OfficialSearch
from flight_baggage_agent.infrastructure.llm.openrouter import OpenRouterModel
from flight_baggage_agent.interfaces.cli.diagnostic import Diagnostic


def add_research_options(parser):
    parser.add_argument(
        "--pipeline", choices=("single", "parallel"),
        help="Chọn luồng hiện tại (single) hoặc nghiên cứu song song theo vấn đề (parallel).",
    )
    parser.add_argument(
        "--retrieval", choices=("baseline", "v1", "v2", "v3", "v4"),
        help="V1 thêm câu gốc, V2 thêm Ontology, V3 thêm Doc2Query, V4 kèm gợi ý.",
    )
    for flag, label in (
        ("original", "câu gốc của hành khách"),
        ("ontology", "tìm theo nút Ontology v1"),
        ("doc2query", "tìm các câu Doc2Query bằng BGE-M3"),
        ("suggestions", "gửi gợi ý cho agent"),
    ):
        parser.add_argument("--" + flag, action=argparse.BooleanOptionalAction, help=label)
    parser.add_argument("--nodes-per-axis", type=int, help="Số nút mỗi cây, mặc định 3.")
    parser.add_argument("--expansions", type=int, help="Số truy vấn mở rộng mỗi lần tìm, mặc định 3.")
    parser.add_argument("--hints", type=int, help="Số câu gợi ý, mặc định 3.")
    parser.add_argument(
        "--search-tool", choices=("search_knowledge", "research"),
        help=f"Mặc định dùng {DEFAULT_SEARCH_TOOL} để tra cứu theo câu hỏi. Chọn search_knowledge để đối chứng.",
    )
    parser.add_argument(
        "--compact-results", action=argparse.BooleanOptionalAction,
        help="Ẩn metadata kỹ thuật trong kết quả gửi model. Mặc định tắt.",
    )
    parser.add_argument(
        "--document-context", action=argparse.BooleanOptionalAction,
        help="Kèm tóm tắt và các đề mục gần đoạn tìm thấy. Mặc định bật.",
    )


def search_options(args, prior=None, *, default="baseline"):
    selected = getattr(args, "retrieval", None)
    if getattr(args, "pipeline", None) == "parallel":
        default = "v4" if getattr(args, "backend", None) == "openrouter" else "v2"
    overrides = {
        key: getattr(args, key) for key in SearchOptions.model_fields
        if getattr(args, key, None) is not None
    }
    if prior and not selected:
        return SearchOptions(**{**prior, **overrides})
    return SearchOptions.profile(selected or default, **overrides)


def research_options(args, prior=None):
    prior = prior or {}
    return {
        key: prior.get(key, default) if getattr(args, key, None) is None else getattr(args, key)
        for key, default in (
            ("compact_results", False), ("document_context", True),
            ("search_tool", DEFAULT_SEARCH_TOOL), ("pipeline", "single"),
        )
    }


def agent_provider() -> str:
    provider = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
    if provider not in ("gemini", "openrouter"):
        raise ValueError("LLM_PROVIDER phải là gemini hoặc openrouter.")
    return provider


def build_agent_model() -> GeminiAgentModel | OpenRouterModel:
    if agent_provider() == "openrouter":
        return OpenRouterModel.from_env()
    return GeminiAgentModel.from_env()


def clean_trace(event):
    secrets = [
        os.getenv(env, "").strip()
        for env in ("GEMINI_API_KEY", "OPENROUTER_API_KEY", "BRAVE_SEARCH_API_KEY")
    ]

    def clean(value):
        # Redact text before JSON encoding. Long decimals in usage metrics are not phone numbers.
        if isinstance(value, str):
            for key in secrets:
                if key:
                    value = value.replace(key, "…")
            # Preserve OpenRouter generation IDs for matching usage against billing logs.
            if re.fullmatch(r"gen-\d{10,13}-[a-zA-Z0-9]+", value):
                return value
            return redact(value)
        if isinstance(value, dict):
            return {clean(k): clean(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [clean(v) for v in value]
        return value

    return clean(event)


def trace(event):
    print(json.dumps(clean_trace(event), ensure_ascii=False), file=sys.stderr)


def run_agent(args, adapter, questions):
    model = build_agent_model()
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
    diagnostic = Diagnostic() if getattr(args, "diagnostic", False) else None

    def observe(event):
        if diagnostic:
            diagnostic(clean_trace(event))
        if args.trace:
            trace(event)

    agent = BaggageAgent(
        model,
        adapter,
        top_k=args.top_k,
        max_requests=args.max_requests,
        strict=args.strict,
        web=web,
        trace=observe if args.trace or diagnostic else None,
        search_options=adapter.search_options,
        **research_options(args),
    )
    shared = Session(trip=trip) if args.chat else None

    def ask(question):
        started = monotonic()
        tokens = model.total_tokens
        encoder = adapter.retriever.query_encoder
        before = getattr(encoder, "requests_sent", 0)
        cost_before = getattr(encoder, "cost", 0.0)
        sent = model.requests_sent
        if diagnostic:
            diagnostic.begin(clean_trace(question), agent.pipeline, model.model, agent.max_requests)

        def metrics():
            return {
                "provider": agent_provider(),
                "model": model.model,
                **({"cost_usd": model.turn_cost_usd} if isinstance(model, OpenRouterModel) else {}),
                "generation_requests": model.requests_sent - sent,
                "tokens": model.total_tokens - tokens,
                "embedding_requests": getattr(encoder, "requests_sent", 0) - before,
                "embedding_cost_usd": getattr(encoder, "cost", 0.0) - cost_before,
                "seconds": round(monotonic() - started, 2),
            }

        try:
            answer = agent.ask(question, shared or Session(trip=trip))
        except (Exception, KeyboardInterrupt):
            if diagnostic:
                diagnostic.end(metrics(), failed=True)
            raise
        if any(s["mode"] == "bm25_fallback" for s in answer.searches):
            print("Một số truy vấn chỉ dùng BM25 vì không lấy được embedding.", file=sys.stderr)
        if any(s.get("fallback_reason") == "partial_vector_coverage" for s in answer.searches):
            print("Chỉ mục vector chỉ bao phủ một phần kho. Các phần còn lại dùng BM25.", file=sys.stderr)
        if any(s.get("rerank_error") for s in answer.searches):
            print("Xếp hạng lại gặp lỗi. Đã giữ thứ tự tìm kiếm ban đầu.", file=sys.stderr)
        if diagnostic:
            if agent.pipeline == "single":
                diagnostic.search(clean_trace(answer.searches))
            diagnostic.end(metrics())
        print(answer.render(), flush=True)
        if args.trace:
            trace({**metrics(), "generation_requests": answer.requests, "searches": answer.searches})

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
