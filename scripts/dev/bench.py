"""Run independent questions through the same draft agent as inspect_retrieval --answer."""

import argparse
import csv
import hashlib
import io
from contextlib import ExitStack
import json
import math
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

import httpx
from pydantic_core import to_jsonable_python

from flight_baggage_agent.application.orchestrators.baggage_agent import (
    DEFAULT_MAX_REQUESTS,
    PARALLEL_REQUESTS,
    BaggageAgent,
)
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.interfaces.cli.agent import (
    add_research_options,
    agent_provider,
    build_agent_model,
    clean_trace,
    research_options,
    search_options,
)
from flight_baggage_agent.interfaces.cli.diagnostic import Diagnostic
from flight_baggage_agent.interfaces.cli.retrieval import DATA, ONTOLOGY, ROOT, backend
from flight_baggage_agent.knowledge.retrieval import GeminiQueryEncoder, OpenRouterEncoder
from flight_baggage_agent.knowledge.retrieval.openrouter_reranker import OpenRouterReranker

QUESTIONS = DATA / "eval/domain/independent-baggage-questions-30.txt"
RUNS = ROOT / "tmp/bench"
STOP_CODES = {401, 402, 403, 404, 429}


def now():
    return datetime.now(UTC)


def write(path, text):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def as_json(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def metadata(response):
    """Only billing and routing information. Never store headers or opaque model state."""
    info = {"http_status": response.status_code}
    try:
        data = response.json()
    except ValueError:
        return info
    if not isinstance(data, dict):
        return info
    error = data.get("error")
    if isinstance(error, dict) and isinstance(error.get("code"), int):
        info["error_code"] = error["code"]
    for key in ("id", "responseId", "model", "modelVersion", "provider"):
        if isinstance(data.get(key), str):
            info[key] = data[key]
    choices = data.get("choices") or data.get("candidates")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        choice = choices[0]
        info["finish_reason"] = choice.get("finish_reason") or choice.get("finishReason")
    usage = data.get("usage") or data.get("usageMetadata")
    if isinstance(usage, dict):
        info["usage"] = {
            k: v for k, v in usage.items() if type(v) in (int, float) and math.isfinite(v)
        }
        for key in ("prompt_tokens_details", "completion_tokens_details", "cost_details"):
            if isinstance(usage.get(key), dict):
                info["usage"][key] = {
                    k: v
                    for k, v in usage[key].items()
                    if type(v) in (int, float) and math.isfinite(v)
                }
    return info


class Trace:
    def __init__(self, stream, diagnostic=None):
        self.diagnostic = diagnostic
        self.stream = stream
        self.start = self.request_start = monotonic()
        self.responses = []
        self.searches = []
        self.thresholds = False
        self.shown = {}
        self.prompt = None

    def emit(self, event):
        if event.get("stage") == "selection":
            for row in event["result"].get("matches", ()):
                if "chunk_id" in row:
                    self.shown[row["ref"]] = row["chunk_id"]
        if "request" in event:
            self.request_start = monotonic()
            if event["request"] == 1:
                self.prompt = event["input"]["question"]
            else:
                inputs = event["input"]
                for result in [inputs] if isinstance(inputs, dict) else inputs:
                    for key in ("matches", "neighbours", "passages"):
                        for row in result.get(key, []):
                            if "chunk_id" in row:
                                self.shown[row["ref"]] = row["chunk_id"]
        line = {
            "at": now().isoformat(),
            "elapsed_s": round(monotonic() - self.start, 4),
            **clean_trace(event),
        }
        print(as_json(line), file=self.stream, flush=True)
        if self.diagnostic:
            self.diagnostic(line)

    def generation(self, response):
        metrics = metadata(response)
        metrics["seconds"] = round(monotonic() - self.request_start, 4)
        self.responses.append(metrics)
        self.emit({"generation": metrics})

    def embed(self, url, headers, payload, timeout):
        start = monotonic()
        try:
            response = httpx.post(url, headers=headers, json=payload, timeout=timeout)
        except httpx.HTTPError as exc:
            self.emit(
                {
                    "embedding": {
                        "error": type(exc).__name__,
                        "seconds": round(monotonic() - start, 4),
                    }
                }
            )
            raise
        self.emit({"embedding": {**metadata(response), "seconds": round(monotonic() - start, 4)}})
        return response

    def retrieval(self, query, response):
        hits = [
            {
                "rank": None if self.thresholds else rank,
                "chunk_id": h.chunk.chunk_id,
                "source_id": h.chunk.source_id,
                "score": h.score,
                "rerank_score": h.rerank_score,
                "match_level": h.match_level,
                "section_id": h.section_id,
                "section_title": h.section_title,
                "level_scores": h.level_scores,
                "bm25_score": h.bm25_score,
                "vector_score": h.vector_score,
                "title": h.document.title,
                "locator": h.chunk.locator.format_locator(),
            }
            for rank, h in enumerate(response.hits, 1)
        ]
        search = {
            **response.model_dump(mode="json", exclude={"hits"}),
            "query": query.model_dump(mode="json", exclude={"top_k"} if self.thresholds else set()),
            "hits": hits,
        }
        self.searches.append(search)
        self.emit({"retrieval": search})


def run_case(path, question, number, mode, adapter, config, *, diagnostic=False):
    path.mkdir(parents=True)
    model = build_agent_model()
    answer = None
    status, error = "ok", None
    started = now().isoformat()
    with ExitStack() as stack:
        stream = stack.enter_context((path / "trace.jsonl").open("x", encoding="utf-8"))
        report = None
        if diagnostic:
            out = stack.enter_context((path / "diagnostic.txt").open("x", encoding="utf-8"))
            report = Diagnostic(out)
            report.begin(clean_trace(question), config["pipeline"], model.model, config["max_requests"])
        trace = Trace(stream, report)
        trace.thresholds = config["pipeline"] == "parallel"
        model.on_response = trace.generation
        adapter.on_retrieval = trace.retrieval
        # A shared read-only index, but no shared conversation, query cache or counters.
        factory = {"gemini": GeminiQueryEncoder, "openrouter": OpenRouterEncoder}.get(mode)
        encoder = factory(http_post=trace.embed) if factory else None
        adapter.retriever.query_encoder = encoder
        agent = BaggageAgent(
            model,
            adapter,
            top_k=config["top_k"] or 3,
            no_request_limit=config["max_requests"] is None,
            max_requests=config["max_requests"],
            strict=False,
            trace=trace.emit,
            compact_results=config["compact_results"],
            document_context=config["document_context"],
            search_tool=config["search_tool"],
            pipeline=config.get("pipeline", "single"),
            search_options=adapter.search_options,
        )
        try:
            answer = agent.ask(question)
        except KeyboardInterrupt:
            status, error = "interrupted", "Đã dừng theo yêu cầu."
        except ModelError as exc:
            status, error = "error", clean_trace(str(exc))
        except Exception as exc:  # noqa: BLE001 - isolate individual cases
            # Unexpected exceptions may contain full provider payloads.
            status, error = "error", type(exc).__name__
        if error:
            trace.emit({"error": error})
        if report:
            if config["pipeline"] == "single" and answer:
                report.search(clean_trace(answer.searches))
            report.end({
                "seconds": monotonic() - trace.start,
                "generation_requests": model.requests_sent,
                "tokens": model.total_tokens,
                "embedding_requests": getattr(encoder, "requests_sent", 0),
                "embedding_cost_usd": getattr(encoder, "cost", 0.0),
                "cost_usd": getattr(model, "turn_cost_usd", None),
            }, failed=bool(error))
            if answer:
                report.line("\n" + clean_trace(answer.render()))
    costs = [m.get("usage", {}).get("cost") for m in trace.responses]
    reported = [v for v in costs if v is not None and v >= 0]
    total = round(math.fsum(reported), 12) if reported else None
    last = (
        trace.responses[-1]
        if trace.responses and len(trace.responses) == model.requests_sent
        else {}
    )
    modes = [q["retrieval_mode"] for q in trace.searches]
    ranked = [q for q in trace.searches if q.get("rerank_model")]
    result = {
        "case": number,
        "backend": mode,
        "attempt": path.name,
        "started_at": started,
        "status": status,
        "error": error,
        "http_code": last.get("error_code", last.get("http_status")),
        "seconds": round(monotonic() - trace.start, 3),
        "provider": config["provider"],
        "model": model.model,
        "generation_requests": model.requests_sent,
        "embedding_requests": getattr(encoder, "requests_sent", 0),
        "embedding_cost_usd": getattr(encoder, "cost", 0.0),
        "rerank_requests": len(ranked),
        "rerank_failures": sum(bool(q["rerank_error"]) for q in ranked),
        "rerank_cost_usd": math.fsum(q["rerank_cost_usd"] or 0 for q in ranked),
        "rerank_unknown_cost": sum(q["rerank_cost_usd"] is None for q in ranked),
        "tokens": model.total_tokens,
        "token_usage_complete": len(trace.responses) == model.requests_sent
        and all(
            "total_tokens" in m.get("usage", {}) or "totalTokenCount" in m.get("usage", {})
            for m in trace.responses
        ),
        "reported_cost_usd": total,
        "cost_complete": len(reported) == model.requests_sent,
        "search_count": len(modes),
        "fallback_count": modes.count("bm25_fallback"),
        "shown_count": len(trace.shown),
        "citation_count": len(answer.citations) if answer else 0,
        "prompt_changed": trace.prompt != question,
        "trace": f"{number:02d}/{mode}/{path.name}/trace.jsonl",
        "question": question,
        "sent_question": trace.prompt,
        "modes": modes,
        "shown": trace.shown,
        "generations": trace.responses,
        "retrievals": trace.searches,
        "answer": to_jsonable_python(answer) if answer else None,
        "rendered": answer.render() if answer else error,
    }
    # The fixed input file and its exact wording are preserved separately from the redacted prompt.
    result = {**clean_trace(result), "question": question, "started_at": started}
    write(path / "result.json", as_json(result) + "\n")
    return result


def summarize(folder, attempts, config):
    # The latest attempt is the answer. Prior failed attempts still count towards spending.
    latest = {(r["case"], r["backend"]): r for r in attempts}
    rows = [latest[key] for key in sorted(latest)]
    costs = [r["reported_cost_usd"] for r in attempts if r["reported_cost_usd"] is not None]
    totals = {
        "expected": config["limit"] * len(config["backends"]),
        "attempts": len(attempts),
        "answered": sum(r["status"] == "ok" for r in rows),
        "changed_questions": sorted({r["case"] for r in rows if r["prompt_changed"]}),
        "failed_or_interrupted": sum(r["status"] != "ok" for r in rows),
        "reported_cost_usd": round(math.fsum(costs), 12) if costs else None,
        "embedding_cost_usd": round(
            math.fsum(r.get("embedding_cost_usd", 0.0) for r in attempts), 12
        ),
        **{
            key: sum(r.get(key, 0) for r in attempts)
            for key in ("rerank_requests", "rerank_failures", "rerank_cost_usd", "rerank_unknown_cost")
        },
        "unknown_token_attempts": sum(not r["token_usage_complete"] for r in attempts),
        "unknown_cost_attempts": sum(not r["cost_complete"] for r in attempts),
        **{
            key: sum(r[key] for r in attempts)
            for key in ("generation_requests", "embedding_requests", "tokens", "fallback_count")
        },
    }
    write(folder / "summary.json", as_json(totals) + "\n")
    write(folder / "results.jsonl", "".join(as_json(r) + "\n" for r in rows))
    buf = io.StringIO()
    columns = [
        "case",
        "backend",
        "attempt",
        "status",
        "seconds",
        "generation_requests",
        "embedding_requests",
        "embedding_cost_usd",
        "rerank_requests",
        "rerank_failures",
        "rerank_cost_usd",
        "rerank_unknown_cost",
        "tokens",
        "token_usage_complete",
        "reported_cost_usd",
        "cost_complete",
        "search_count",
        "fallback_count",
        "shown_count",
        "citation_count",
        "prompt_changed",
        "http_code",
        "error",
        "question",
    ]
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(attempts)
    write(folder / "attempts.csv", "\ufeff" + buf.getvalue())

    progress = f"{totals['answered']}/{totals['expected']} câu trả lời · {totals['generation_requests']} lượt gọi model · {totals['embedding_requests']} lượt embedding"
    cost = f"{totals['reported_cost_usd']:.8f} USD" if costs else "chưa có số liệu"
    lines = [
        "# Kiểm thử hành lý",
        progress,
        f"Chi phí tạo câu trả lời do nhà cung cấp báo · {cost}. Có {totals['unknown_cost_attempts']} lần thử thiếu số liệu. Chi phí embedding ghi nhận riêng {totals['embedding_cost_usd']:.8f} USD.",
        "Kết quả là bản thử nghiệm chưa chấm độ chính xác. Thống kê tính cả những lần thử lại.",
    ]
    if totals["rerank_requests"]:
        lines.append(
            f"Xếp hạng lại {totals['rerank_requests']} lượt, lỗi {totals['rerank_failures']} lượt. "
            f"Chi phí ghi nhận {totals['rerank_cost_usd']:.8f} USD, "
            f"còn {totals['rerank_unknown_cost']} lượt thiếu số liệu."
        )
    if totals["changed_questions"]:
        changed = ", ".join(str(n) for n in totals["changed_questions"])
        lines.append(f"Nội dung gửi cho model khác câu gốc ở câu {changed}. Xem hai bản bên dưới.")
    for r in rows:
        n, mode = r["case"], r["backend"]
        rel = f"{n:02d}/{mode}/{r['attempt']}"
        if mode == config["backends"][0]:
            lines.append(f"## Câu {n:02d} · {r['question']}")
        label = {
            "bm25": "BM25",
            "gemini": "BM25 + Gemini embedding",
            "openrouter": "BM25 + BGE-M3",
        }[mode]
        lines.append(f"### {label} · {r['model']}")
        if r["prompt_changed"]:
            lines.append(f"Câu gửi cho model · {r['sent_question']}")
        if r["fallback_count"]:
            lines.append(
                f"⚠ {r['fallback_count']} truy vấn phải dùng BM25 thay cho tìm kiếm kết hợp."
            )
        lines.append(r["rendered"] if r["status"] == "ok" else f"Lỗi · {r['error']}")
        queries = [
            f"- {q['query_text']} ({q['retrieval_mode']}, {len(q['hits'])} đoạn)"
            for q in r["retrievals"]
        ]
        lines.append(
            "Truy vấn\n\n" + "\n".join(queries) if queries else "Không có truy vấn vào kho."
        )
        lines.append(
            f"{r['generation_requests']} lượt gọi · {r['tokens']} token · {r['seconds']} giây · [Chi tiết]({rel}/result.json) · [Trace]({rel}/trace.jsonl)"
        )
    write(folder / "report.md", "\n\n".join(lines) + "\n")
    return totals


def setup(args):
    questions = [
        q.strip() for q in QUESTIONS.read_text(encoding="utf-8-sig").splitlines() if q.strip()
    ]
    if len(questions) != 30 or len(set(questions)) != 30:
        raise ValueError("Cần đúng 30 câu hỏi khác nhau, mỗi câu một dòng.")
    prior = read_json(args.resume / "manifest.json")["config"] if args.resume else {}
    if prior:
        prior.setdefault("search_tool", "search_knowledge")
        prior.setdefault("pipeline", "single")
        prior.setdefault("reranker", None)
        prior.setdefault("search_options", search_options(argparse.Namespace()).model_dump())
    modes = prior.get("backends", ["bm25"])
    if args.backend:
        modes = ["bm25", "gemini"] if args.backend == "both" else [args.backend]
    options = search_options(args, prior.get("search_options"), default="v4" if modes == ["openrouter"] else "v2")
    if options.doc2query and modes != ["openrouter"]:
        raise ValueError("Doc2Query cần --backend openrouter để dùng BGE-M3.")
    files = [
        QUESTIONS,
        DATA / "raw/catalog.json",
        DATA / "processed/chunks.jsonl",
        DATA / "indexes/bm25_v0.json",
        ONTOLOGY,
    ]
    files.extend(sorted((DATA / "processed/document_guides").glob("*.json")))
    files.extend([DATA / "indexes/bm25_document.json", DATA / "indexes/bm25_section.json"])
    if options.semantic:
        files.append(DATA / "processed/ontology/ontology_v1.json")
        if options.doc2query:
            files.append(DATA / "processed/ontology/doc2query_v1.json")
        if "openrouter" in modes:
            files.append(DATA / "indexes/semantic_v1/embeddings_openrouter.npz")
    if "openrouter" in modes:
        files.extend(
            [
                DATA / "indexes/embeddings_openrouter.npz",
                DATA / "indexes/index_manifest_openrouter.json",
            ]
        )
    if "gemini" in modes:
        files.extend(
            [DATA / "indexes/embeddings_gemini_v0.npz", DATA / "indexes/index_manifest_gemini.json"]
        )
    provider = agent_provider()
    model = build_agent_model()
    pipeline = research_options(args, prior)["pipeline"]
    if pipeline == "parallel" and args.top_k is not None:
        raise ValueError("Parallel dùng ngưỡng. Hãy bỏ --top-k.")
    if args.no_request_limit and (pipeline != "parallel" or args.max_requests is not None):
        raise ValueError("--no-request-limit cần --pipeline parallel và không dùng cùng --max-requests.")
    reranker = (OpenRouterReranker.from_env()
                if "openrouter" in modes and pipeline == "single" else None)
    default_limit = PARALLEL_REQUESTS if pipeline == "parallel" else DEFAULT_MAX_REQUESTS
    config = {
        "backends": modes,
        "search_options": options.model_dump(),
        "reranker": (
            {"model": reranker.model, "candidates": reranker.candidates} if reranker else None
        ),
        **research_options(args, prior),
        "provider": provider,
        "model": model.model,
        "limit": args.limit if args.limit is not None else prior.get("limit", 30),
        "top_k": None if pipeline == "parallel" else (
            args.top_k if args.top_k is not None else prior.get("top_k", 3)
        ),
        "max_requests": None if args.no_request_limit else (
            args.max_requests
            if args.max_requests is not None
            else prior.get("max_requests", default_limit)
        ),
        "strict": False,
        "embedding_model": (
            OpenRouterEncoder.model_name
            if "openrouter" in modes
            else GeminiQueryEncoder().model_name if "gemini" in modes else None
        ),
        "web": False,
        "sha256": {
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files
        },
    }
    if not 1 <= config["limit"] <= 30 or (
        pipeline == "single" and not (1 <= config["top_k"] <= 50 and 1 <= config["max_requests"])
    ):
        raise ValueError("Cần 1–30 câu, top-k từ 1–50 và ít nhất 1 lượt gọi.")
    if pipeline == "parallel":
        if config["max_requests"] is not None and not 6 <= config["max_requests"] <= 24:
            raise ValueError("Luồng parallel cần từ 6 đến 24 lượt gọi.")
        if config["search_tool"] != "research" or not options.ontology or not options.original:
            raise ValueError("Luồng parallel cần research, câu gốc và Ontology.")
    if args.resume and config != prior:
        raise ValueError("Cấu hình, bộ câu hỏi hoặc kho dữ liệu đã thay đổi. Hãy tạo lần chạy mới.")
    adapters = {mode: backend(mode, options) for mode in modes}
    if reranker:
        adapters["openrouter"].retriever.reranker = reranker
    for mode, adapter in adapters.items():
        if mode == "bm25":
            continue
        retriever = adapter.retriever
        vector, encoder = retriever.vector, retriever.query_encoder
        if (
            not vector.is_available
            or vector.dimension != encoder.dimension
            or vector.model_name != encoder.model_name
        ):
            raise ValueError(f"Chỉ mục không khớp với model embedding {mode}.")
    return questions[: config["limit"]], config, adapters


def bench(args):
    questions, config, adapters = setup(args)
    folder = args.resume or RUNS / now().strftime("%Y%m%dT%H%M%S-%fZ")
    attempts = (
        [read_json(p) for p in sorted(folder.glob("[0-9][0-9]/*/try-*/result.json"))]
        if args.resume
        else []
    )
    done = {(r["case"], r["backend"]) for r in attempts if r["status"] == "ok"}
    if config["reranker"]:
        print("Bật xếp hạng lại qua OpenRouter · có phí riêng.")
    todo = [
        (n, mode, q)
        for n, q in enumerate(questions, 1)
        for mode in adapters
        if (n, mode) not in done
    ]
    gates = config["search_options"].get("thresholds")
    policy = (f"cosine ≥ {gates['min_cosine']} hoặc BM25 chuẩn hóa ≥ {gates['min_bm25']}"
              if gates else f"top-k {config['top_k']}")
    print(f"{config['provider']} · {config['model']} · {config['pipeline']} · "
          f"{', '.join(adapters)} · {policy}")
    limit = ("không giới hạn lượt sinh" if config["max_requests"] is None
             else f"tối đa {len(todo) * config['max_requests']} lượt gọi model")
    print(f"{len(questions)} câu độc lập · còn {len(todo)} lần chạy · {limit}, chưa tính embedding.")
    print("Tra cứu", config["search_options"])
    if args.dry_run:
        print("Đã kiểm tra cấu hình và chỉ mục ngoại tuyến. Chưa gọi API.")
        return 0
    if not args.resume:
        folder.mkdir(parents=True)
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
        )
        write(
            folder / "manifest.json",
            as_json(
                {"created_at": now().isoformat(), "git": revision.stdout.strip(), "config": config}
            )
            + "\n",
        )
        (folder / "questions.txt").write_bytes(QUESTIONS.read_bytes())
    print(f"Kết quả · {folder}", flush=True)
    totals = summarize(folder, attempts, config)
    for number, mode, question in todo:
        case = folder / f"{number:02d}" / mode
        path = case / f"try-{len(list(case.glob('try-*'))) + 1:03d}"
        print(f"[{number:02d}/{len(questions)} · {mode}] {question}", flush=True)
        result = run_case(
            path, question, number, mode, adapters[mode], config, diagnostic=args.diagnostic,
        )
        attempts.append(result)
        totals = summarize(folder, attempts, config)
        print(
            f"  {result['error'] or 'Đã lưu'} · {result['seconds']} giây · {result['tokens']} token · {result['fallback_count']} truy vấn dự phòng",
            flush=True,
        )
        if result["status"] == "interrupted" or result["http_code"] in STOP_CODES:
            break
    print(f"Đã trả lời {totals['answered']}/{totals['expected']} · {folder / 'report.md'}")
    if totals["answered"] != totals["expected"]:
        print(f"Chạy tiếp bằng ./scripts/dev/bench.sh --resume {folder}")
        return 1
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Chạy 30 câu riêng biệt. Mặc định gọi API thật và tra cứu BM25."
    )
    parser.add_argument(
        "--backend",
        choices=("bm25", "gemini", "openrouter", "both"),
        help="openrouter dùng BM25 và BGE-M3. both so sánh BM25 với Gemini.",
    )
    parser.add_argument("--limit", type=int, help="Chạy N câu đầu tiên.")
    add_research_options(parser)
    parser.add_argument(
        "--diagnostic", action="store_true",
        help="Ghi báo cáo dễ đọc vào diagnostic.txt cho từng câu.",
    )
    parser.add_argument("--top-k", type=int, help="Số đoạn mỗi truy vấn, mặc định 3.")
    parser.add_argument(
        "--max-requests", type=int,
        help=f"Lượt gọi mỗi câu, mặc định single {DEFAULT_MAX_REQUESTS}, parallel {PARALLEL_REQUESTS}."
    )
    parser.add_argument(
        "--resume", type=Path, help="Thư mục lần chạy trước. Chỉ thử lại câu lỗi hoặc chưa xong."
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Kiểm tra tại máy, không gửi yêu cầu API."
    )
    try:
        return bench(parser.parse_args())
    except (OSError, ModelError, ValueError) as exc:
        print(clean_trace(str(exc)), file=sys.stderr)
        return 2


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
