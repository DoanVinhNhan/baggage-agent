"""Composition root for a console session. No history or traces persisted by default."""

import argparse
import json
import os
import re
import sys
from io import BytesIO
from pathlib import Path
from time import monotonic

from PIL import Image
from pydantic import ValidationError

from flight_baggage_agent.application.orchestrators.baggage_agent import (
    DEFAULT_SEARCH_TOOL,
    BaggageAgent,
    Session,
)
from flight_baggage_agent.application.ports.agent import InputImage
from flight_baggage_agent.application.ports.baggage import Capability
from flight_baggage_agent.application.ports.retriever import CandidateThresholds, SearchOptions
from flight_baggage_agent.application.queries.agent_sources import redact
from flight_baggage_agent.domain.models.trip import Trip
from flight_baggage_agent.infrastructure.llm.agent import GeminiAgentModel
from flight_baggage_agent.infrastructure.llm.official_search import OfficialSearch
from flight_baggage_agent.infrastructure.llm.openrouter import OpenRouterModel
from flight_baggage_agent.interfaces.cli.diagnostic import Diagnostic


def add_research_options(parser):
    parser.add_argument(
        "--pipeline", choices=("single", "parallel"),
        help="Nghiên cứu song song theo vấn đề (parallel) hoặc dùng luồng đối chứng (single).",
    )
    parser.add_argument(
        "--retrieval", choices=("baseline", "v1", "v2", "v3", "v4"),
        help="V1 thêm câu gốc, V2 thêm Ontology, V3 thêm Doc2Query, V4 kèm gợi ý.",
    )
    for flag, label in (
        ("original", "câu gốc của hành khách"),
        ("ontology", "tìm theo nút Ontology v1"),
        ("doc2query", "Doc2Query (parallel chỉ gợi ý từ các nút đã chọn)"),
        ("suggestions", "gửi gợi ý cho agent"),
    ):
        parser.add_argument("--" + flag, action=argparse.BooleanOptionalAction, help=label)
    parser.add_argument("--no-request-limit", action="store_true", default=None,
                        help="Parallel chạy không giới hạn lượt sinh và số lần gọi công cụ. Có thể tăng phí API.")
    parser.add_argument("--min-cosine", type=float, help="Ngưỡng cosine cho parallel, mặc định 0.60.")
    parser.add_argument("--min-bm25", type=float, help="Ngưỡng BM25 chuẩn hóa cho parallel, mặc định 0.46.")
    parser.add_argument("--nodes-per-axis", type=int, help="Số nút mỗi cây trong luồng single, mặc định 3.")
    parser.add_argument("--expansions", type=int, help="Số truy vấn mở rộng trong luồng single, mặc định 3.")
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


def read_image(path: Path) -> InputImage:
    """Check the file itself and keep its original bytes, including the label text."""
    path = path.expanduser()
    if not path.is_file():
        raise ValueError(f"Không tìm thấy tệp ảnh {path}.")
    data = path.read_bytes()
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as image:
            mime = Image.MIME[image.format]
            image.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError("Không đọc được ảnh. Hãy dùng tệp JPEG, PNG hoặc WebP hợp lệ.") from exc
    return InputImage(mime, data)


def add_agent_arguments(parser):
    parser.add_argument(
        "--capability", type=Capability, default=Capability.AGENT,
        choices=(Capability.AGENT, Capability.CHECK, Capability.ALLOWANCE),
        help="Phạm vi Baggage Agent. Mặc định dùng baggage_agent để kiểm tra tổng hợp.",
    )
    parser.add_argument(
        "--image", type=Path, action="append", default=[], metavar="FILE",
        help="Đính kèm ảnh JPEG, PNG hoặc WebP cho câu đầu. Lặp --image để gửi nhiều ảnh.",
    )
    parser.add_argument(
        "--strict", action="store_true", help="Kiểm tra cấu trúc và trích dẫn của phản hồi cuối."
    )
    add_research_options(parser)
    parser.add_argument("--top-k", type=int, help="Số đoạn mỗi truy vấn cho single, mặc định 5.")
    parser.add_argument(
        "--chat", action="store_true", help="Giữ cuộc trò chuyện và hành lý trong bộ nhớ."
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        help="In ngữ cảnh công cụ ra stderr. Chỉ dùng với dữ liệu thử.",
    )
    parser.add_argument(
        "--diagnostic", action="store_true",
        help="In các bước, nguồn, kết quả từng nhánh và số liệu ra stderr.",
    )
    parser.add_argument("--flight", type=Path, help="Tệp Trip của hành trình đã biết.")
    parser.add_argument(
        "--max-requests", type=int,
        help="Giới hạn lượt sinh của một câu hỏi (single 8, parallel 12)."
    )
    parser.add_argument(
        "--web", action="store_true", help="Tìm web qua Brave Search, chỉ dùng trong luồng single."
    )


def validate_agent_arguments(parser, args):
    if args.web and args.capability is not Capability.AGENT:
        parser.error("--web chỉ dùng với baggage_agent trong luồng single.")
    if args.image and getattr(args, "cases", False):
        parser.error("--image chỉ dùng cho một câu hỏi hoặc phiên trò chuyện.")
    if args.no_request_limit and (args.pipeline != "parallel" or args.max_requests is not None):
        parser.error("--no-request-limit cần --pipeline parallel và không dùng cùng --max-requests.")
    if args.pipeline == "parallel" and args.top_k is not None:
        parser.error("Parallel dùng --min-cosine và --min-bm25. Hãy bỏ --top-k.")
    if args.top_k is None:
        args.top_k = 5
    if not 1 <= args.top_k <= 50:
        parser.error("--top-k phải nằm trong khoảng 1 đến 50.")


def search_options(args, prior=None, *, default="baseline"):
    selected = getattr(args, "retrieval", None)
    if getattr(args, "pipeline", None) == "parallel":
        default = "v4" if getattr(args, "backend", None) == "openrouter" else "v2"
    overrides = {
        key: getattr(args, key) for key in SearchOptions.model_fields
        if getattr(args, key, None) is not None
    }
    gates = {key: getattr(args, key) for key in ("min_cosine", "min_bm25")
             if getattr(args, key, None) is not None}
    if getattr(args, "pipeline", None) == "parallel" or (prior and prior.get("thresholds")):
        overrides["expansions"] = 0
        previous = (prior or {}).get("thresholds") or {}
        overrides["thresholds"] = CandidateThresholds(**{**previous, **gates})
    elif gates:
        raise ValueError("Ngưỡng chọn đoạn cần --pipeline parallel.")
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
    router_only = os.getenv("OPENROUTER_API_KEY") and not os.getenv("GEMINI_API_KEY")
    provider = os.getenv("LLM_PROVIDER", "openrouter" if router_only else "gemini").strip().lower()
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
    pending = [read_image(path) for path in args.image]
    model = build_agent_model()
    web = None
    if args.web:
        key = os.getenv("BRAVE_SEARCH_API_KEY")
        if not key:
            raise ValueError("Cần BRAVE_SEARCH_API_KEY để dùng --web.")
        web = OfficialSearch(key)
    trip = read_trip(args.flight)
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
        no_request_limit=bool(args.no_request_limit),
        strict=args.strict,
        web=web,
        trace=observe if args.trace or diagnostic else None,
        search_options=adapter.search_options,
        **research_options(args),
    )
    shared = Session(trip=trip) if args.chat else None

    def ask(question):
        session = shared or Session(trip=trip)
        images = tuple(pending)
        has_images = bool(images or session.image_history)
        model_name = model.vision_model if has_images and isinstance(model, OpenRouterModel) else model.model
        started = monotonic()
        tokens = model.total_tokens
        encoder = adapter.retriever.query_encoder
        before = getattr(encoder, "requests_sent", 0)
        cost_before = getattr(encoder, "cost", 0.0)
        sent = model.requests_sent
        if diagnostic:
            diagnostic.begin(clean_trace(question), agent.pipeline, model_name, agent.max_requests)

        def metrics():
            return {
                "provider": agent_provider(),
                "model": model_name,
                **({"cost_usd": model.turn_cost_usd} if isinstance(model, OpenRouterModel) else {}),
                "generation_requests": model.requests_sent - sent,
                "tokens": model.total_tokens - tokens,
                "embedding_requests": getattr(encoder, "requests_sent", 0) - before,
                "embedding_cost_usd": getattr(encoder, "cost", 0.0) - cost_before,
                "seconds": round(monotonic() - started, 2),
            }

        try:
            answer = agent.ask(question, session, images=images, capability=args.capability)
            pending.clear()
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
    if args.chat:
        def reset():
            nonlocal shared
            shared = Session(trip=trip)

        chat_loop(ask, reset, pending)


def read_trip(path):
    try:
        return Trip.model_validate_json(path.read_bytes()) if path else Trip()
    except ValidationError:
        raise ValueError("Tệp hành trình không hợp lệ. Kiểm tra định dạng Trip.") from None


def chat_loop(ask, reset, pending):
    while True:
        try:
            prefix = f"[{len(pending)} ảnh] " if pending else ""
            text = input(prefix + "Bạn › ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text in ("/exit", "/quit"):
            break
        if text == "/image" or text.startswith("/image "):
            path = text[len("/image"):].strip()
            if not path:
                print("Dùng /image đường-dẫn-ảnh để đính kèm ảnh cho câu tiếp theo.")
                continue
            if path[0] in ("'", '"') and path[-1] == path[0]:
                path = path[1:-1]
            try:
                pending.append(read_image(Path(path)))
            except (OSError, ValueError) as exc:
                print(exc, file=sys.stderr)
            continue
        if text == "/reset":
            pending.clear()
            reset()
            print("Đã bắt đầu phiên mới.")
        elif text:
            ask(text)
