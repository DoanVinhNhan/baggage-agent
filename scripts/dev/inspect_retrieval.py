"""Inspect a normalized example or the normalization regression set, without deciding."""

import argparse
import json
import os
from collections.abc import Iterator
from pathlib import Path

from flight_baggage_agent.application.orchestrators.retrieval_executor import execute_plan
from flight_baggage_agent.application.orchestrators.retrieval_planner import (
    PlanningError,
    RetrievalPlanner,
)
from flight_baggage_agent.domain.models.input import AgentInput, NormalizedInput
from flight_baggage_agent.domain.models.retrieval import RetrievalPlan
from flight_baggage_agent.knowledge.retrieval import GeminiQueryEncoder, KnowledgeRetriever
from flight_baggage_agent.knowledge.retrieval.adapter import KnowledgeRetrievalAdapter

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
ONTOLOGY = DATA / "processed/ontology/ontology_v0.json"
EXAMPLE = ROOT / "tests/fixtures/retrieval/fish_sauce.json"


def inputs(path: Path, cases: bool) -> Iterator[NormalizedInput]:
    if not cases:
        yield NormalizedInput.model_validate_json(path.read_bytes())
        return
    # Keep direct NormalizedInput inspection available without the optional input layer.
    from flight_baggage_agent.application.ports.language_model import ModelError
    from flight_baggage_agent.interfaces.cli.input_normalizer import build_normalizer

    try:
        normalizer = build_normalizer(ONTOLOGY)
    except ModelError as exc:
        raise ValueError(str(exc)) from None
    for case in json.loads(path.read_text(encoding="utf-8"))["cases"]:
        # Ignore expected outputs, including intent, categories and measurements.
        try:
            yield normalizer.normalize(
                AgentInput(conversation_id=case["id"], raw_text=case["text"])
            )
        except ModelError as exc:
            raise ValueError(f"Lỗi đọc câu {case['id']}. {exc}") from None


def backend(mode: str) -> KnowledgeRetrievalAdapter | None:
    if mode == "plan":
        return None
    embeddings = manifest = encoder = None
    if mode == "gemini":
        embeddings = DATA / "indexes/embeddings_gemini_v0.npz"
        manifest = DATA / "indexes/index_manifest_gemini.json"
        if not embeddings.is_file() or not manifest.is_file():
            raise FileNotFoundError("Thiếu chỉ mục Gemini hoặc tệp mô tả chỉ mục.")
        if not os.environ.get("GEMINI_API_KEY"):
            raise ValueError("Chưa đặt GEMINI_API_KEY.")
        encoder = GeminiQueryEncoder()
    return KnowledgeRetrievalAdapter(
        KnowledgeRetriever.from_paths(
            catalog_path=DATA / "raw/catalog.json",
            chunks_path=DATA / "processed/chunks.jsonl",
            bm25_path=DATA / "indexes/bm25_v0.json",
            ontology_path=ONTOLOGY,
            embeddings_path=embeddings,
            index_manifest_path=manifest,
            query_encoder=encoder,
        )
    )


def report(plan: RetrievalPlan, adapter: KnowledgeRetrievalAdapter | None) -> None:
    planned = {n.item_id for n in plan.needs}
    for item in plan.normalized_input.items:
        if item.item_id not in planned:
            print(f"Chưa lập truy vấn cho {item.item_id}. Cần xác nhận tên vật.")
    result = execute_plan(plan, adapter) if adapter else None
    traces = {t.query_id: t for t in result.traces} if result else {}
    for need in plan.needs:
        target = need.item_id or need.baggage_id or "Hành trình"
        print(f"  {target} · {need.segment_id or 'Chưa rõ chặng'} · {need.purpose}")
        for query in need.queries:
            print(f"    {query.query_text}")
            print(
                f"    {query.country or '?'} · {query.carrier or '?'} · {query.flight_date or '?'}"
            )
            if not query.carrier and "airline_policy" in query.doc_categories:
                print("    Chưa xác định hãng khai thác. Cần xác nhận phạm vi chính sách.")
            if result:
                trace = traces[query.query_id]
                print(f"    {trace.retrieval_mode}")
                for warning in (
                    trace.fallback_reason,
                    trace.freshness_warning,
                    trace.conflict_warning,
                ):
                    if warning:
                        print(f"    {warning}")
        if result:
            hits = result.evidence_for(need.need_id)
            if not hits:
                print("    Không tìm thấy đoạn phù hợp với bộ lọc.")
            for rank, hit in enumerate(hits, start=1):
                print(f"    {rank}. {hit.title} · {hit.locator} · {hit.chunk_id}")
                print(f"       {' '.join(hit.excerpt.split())[:160]}")
    if result:
        print(f"Tìm được {len(result.evidence)} đoạn riêng biệt qua {len(result.traces)} truy vấn.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Xem truy vấn và tài liệu tìm được theo từng vật.")
    parser.add_argument("path", nargs="?", type=Path, default=EXAMPLE)
    parser.add_argument(
        "--cases",
        action="store_true",
        help="Gửi câu gốc tới Gemini để đọc đầu vào, kể cả khi tìm bằng BM25.",
    )
    parser.add_argument("--backend", choices=("plan", "bm25", "gemini"), default="plan")
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()
    if not 1 <= args.top_k <= 50:
        parser.error("--top-k phải nằm trong khoảng 1 đến 50.")
    if args.cases and args.path == EXAMPLE:
        parser.error("Hãy chỉ định tệp các tình huống kiểm thử cho --cases.")
    planner = RetrievalPlanner(top_k=args.top_k)
    try:
        adapter = backend(args.backend)
        for context in inputs(args.path, args.cases):
            print(f"\n{context.original_input.conversation_id}")
            try:
                plan = planner.plan(context)
            except PlanningError as exc:
                print(f"Cần làm rõ trước khi tra cứu. {exc}")
                continue
            report(plan, adapter)
    except ModuleNotFoundError as exc:
        if exc.name not in {
            "flight_baggage_agent.application.ports.language_model",
            "flight_baggage_agent.interfaces.cli.input_normalizer",
        }:
            raise
        parser.error("Chế độ --cases cần tích hợp InputNormalizer trước.")
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
