"""Run reproducible 3-way evaluation across BM25, Gemini Free Tier (768d) & Colab BGE-M3 (1024d).

Persists individual backend reports and one consolidated comparison JSON for future analysis:
- ``data/eval/eval_report_bm25_v0.json``
- ``data/eval/eval_report_gemini_v0.json``
- ``data/eval/eval_report_bge_m3_v0.json`` (also mirrors ``data/eval/eval_report_v0.json``)
- ``data/eval/eval_comparison_v0.json`` (metrics + latency + index size + per-query rank table)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from flight_baggage_agent.knowledge.evaluation.evaluator import (  # noqa: E402
    OntologyEvalCase,
    RetrievalEvalCase,
    _load_query_vectors,
    evaluate_knowledge_stack,
)
from flight_baggage_agent.knowledge.metadata.schema import DocumentChunk, SourceCatalog  # noqa: E402
from flight_baggage_agent.knowledge.ontology.matcher import OntologyMatcher  # noqa: E402
from flight_baggage_agent.knowledge.retrieval.bm25_index import BM25Index  # noqa: E402
from flight_baggage_agent.knowledge.retrieval.retriever import (  # noqa: E402
    KnowledgeRetriever,
    RetrievalQuery,
)
from flight_baggage_agent.knowledge.retrieval.vector_index import VectorIndex  # noqa: E402


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _benchmark_backend(
    *,
    backend_id: str,
    label: str,
    catalog: SourceCatalog,
    chunks: list[DocumentChunk],
    ontology: OntologyMatcher,
    bm25_path: Path,
    embeddings_path: Path | None,
    manifest_path: Path | None,
    query_vectors_path: Path | None,
    retrieval_cases: list[RetrievalEvalCase],
    ontology_cases: list[OntologyEvalCase],
    top_k: int,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, dict[str, Any]]]:
    t0 = time.perf_counter()
    bm25 = BM25Index.load(bm25_path) if bm25_path.is_file() else BM25Index.build(chunks)
    if embeddings_path is not None and embeddings_path.is_file():
        vector_idx = VectorIndex.load(embeddings_path, manifest_path)
    else:
        vector_idx = VectorIndex.empty()
    retriever = KnowledgeRetriever(
        catalog=catalog,
        chunks=chunks,
        bm25_index=bm25,
        vector_index=vector_idx,
        ontology_matcher=ontology,
    )
    cold_load_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    q_vecs = _load_query_vectors(query_vectors_path)
    per_query_stats: dict[str, dict[str, Any]] = {}
    t_queries = time.perf_counter()
    for case in retrieval_cases:
        resp = retriever.retrieve(
            RetrievalQuery(
                query_text=case.query_text,
                baggage_type=case.baggage_type,
                carrier=case.carrier,
                flight_date=case.flight_date,
                doc_categories=case.doc_categories,
                top_k=top_k,
                query_vector=q_vecs.get(case.query_id),
            )
        )
        top_sources = [h.document.source_id for h in resp.hits]
        first_rank: int | None = None
        for idx, sid in enumerate(top_sources, start=1):
            if sid in case.expected_source_ids:
                first_rank = idx
                break
        per_query_stats[case.query_id] = {
            "hit_at_5": first_rank is not None,
            "first_match_rank": first_rank,
            "reciprocal_rank": round((1.0 / first_rank) if first_rank is not None else 0.0, 4),
            "top_5_sources": top_sources,
        }
    avg_query_ms = round(((time.perf_counter() - t_queries) * 1000.0) / max(len(retrieval_cases), 1), 2)

    metrics = evaluate_knowledge_stack(
        repo_root=REPO_ROOT,
        catalog=catalog,
        chunks=chunks,
        retriever=retriever,
        retrieval_cases=retrieval_cases,
        ontology_matcher=ontology,
        ontology_cases=ontology_cases,
        top_k=top_k,
        query_vectors_path=query_vectors_path if (query_vectors_path and query_vectors_path.is_file()) else None,
        verify_files_on_disk=True,
    )
    metrics_dict = metrics.model_dump(mode="json")

    if vector_idx.is_available and embeddings_path is not None:
        index_size_kb = round(embeddings_path.stat().st_size / 1024.0, 1)
        indexed_chunks = len(vector_idx.chunk_ids)
        dimension = vector_idx.dimension
        model_name = vector_idx.model_name
    else:
        index_size_kb = round(bm25_path.stat().st_size / 1024.0, 1) if bm25_path.is_file() else 0.0
        indexed_chunks = len(chunks)
        dimension = 0
        model_name = "bm25_lexical"

    summary = {
        "backend_id": backend_id,
        "label": label,
        "model_name": model_name,
        "dimension": dimension,
        "index_file_size_kb": index_size_kb,
        "indexed_chunks": indexed_chunks,
        "total_chunks": len(chunks),
        "cold_load_ms": cold_load_ms,
        "avg_query_ms": avg_query_ms,
        "metrics": metrics_dict,
    }
    return summary, metrics_dict, per_query_stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chạy benchmark 3 chiều và lưu báo cáo chi tiết cho từng chỉ mục")
    parser.add_argument("--catalog", default=str(REPO_ROOT / "data/raw/catalog.json"))
    parser.add_argument("--chunks", default=str(REPO_ROOT / "data/processed/chunks.jsonl"))
    parser.add_argument("--ontology", default=str(REPO_ROOT / "data/processed/ontology/ontology_v0.json"))
    parser.add_argument("--bm25", default=str(REPO_ROOT / "data/indexes/bm25_v0.json"))
    parser.add_argument("--eval-file", default=str(REPO_ROOT / "data/eval/retrieval_queries_v0.json"))
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args(argv)

    catalog = SourceCatalog.model_validate_json(Path(args.catalog).read_text(encoding="utf-8"))
    chunks = [
        DocumentChunk.model_validate(json.loads(line))
        for line in Path(args.chunks).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    ontology = OntologyMatcher.from_json(Path(args.ontology))
    bm25_path = Path(args.bm25)
    bm25 = BM25Index.build(chunks)
    bm25.save(bm25_path)

    eval_data = json.loads(Path(args.eval_file).read_text(encoding="utf-8"))
    ret_cases = [RetrievalEvalCase.model_validate(x) for x in eval_data.get("retrieval_queries", [])]
    ont_cases = [OntologyEvalCase.model_validate(x) for x in eval_data.get("ontology_cases", [])]

    configs = [
        {
            "backend_id": "bm25_only",
            "label": "BM25 + Ontology (Local Fallback)",
            "embeddings": None,
            "manifest": None,
            "query_vectors": None,
            "report_paths": [REPO_ROOT / "data/eval/eval_report_bm25_v0.json"],
        },
        {
            "backend_id": "hybrid_gemini",
            "label": "Hybrid BM25 + gemini-embedding-001 (Primary, Free Tier 768d)",
            "embeddings": REPO_ROOT / "data/indexes/embeddings_gemini_v0.npz",
            "manifest": REPO_ROOT / "data/indexes/index_manifest_gemini.json",
            "query_vectors": REPO_ROOT / "data/eval/query_embeddings_gemini_v0.npz",
            "report_paths": [REPO_ROOT / "data/eval/eval_report_gemini_v0.json"],
        },
        {
            "backend_id": "hybrid_bge_m3",
            "label": "Hybrid BM25 + BAAI/bge-m3 (Colab T4 1024d, Full Private+Public)",
            "embeddings": REPO_ROOT / "data/indexes/embeddings_v0.npz",
            "manifest": REPO_ROOT / "data/indexes/index_manifest.json",
            "query_vectors": REPO_ROOT / "data/eval/query_embeddings_v0.npz",
            "report_paths": [
                REPO_ROOT / "data/eval/eval_report_bge_m3_v0.json",
                REPO_ROOT / "data/eval/eval_report_v0.json",
            ],
        },
    ]

    backend_summaries: dict[str, Any] = {}
    per_backend_queries: dict[str, dict[str, dict[str, Any]]] = {}

    for cfg in configs:
        emb = cfg["embeddings"]
        if emb is not None and not emb.is_file():
            continue
        summary, metrics_dict, q_stats = _benchmark_backend(
            backend_id=cfg["backend_id"],
            label=cfg["label"],
            catalog=catalog,
            chunks=chunks,
            ontology=ontology,
            bm25_path=bm25_path,
            embeddings_path=emb,
            manifest_path=cfg["manifest"],
            query_vectors_path=cfg["query_vectors"],
            retrieval_cases=ret_cases,
            ontology_cases=ont_cases,
            top_k=args.top_k,
        )
        for out_p in cfg["report_paths"]:
            _write_json(out_p, metrics_dict)
        backend_summaries[cfg["backend_id"]] = summary
        per_backend_queries[cfg["backend_id"]] = q_stats

    per_query_comparison: list[dict[str, Any]] = []
    for case in ret_cases:
        row: dict[str, Any] = {
            "query_id": case.query_id,
            "query_text": case.query_text,
            "item_group": case.item_group,
            "baggage_type": case.baggage_type.value if case.baggage_type else "any",
            "carrier": case.carrier,
            "expected_source_ids": case.expected_source_ids,
            "results": {},
        }
        for bid, q_map in per_backend_queries.items():
            if case.query_id in q_map:
                row["results"][bid] = q_map[case.query_id]
        per_query_comparison.append(row)

    comparison_payload = {
        "benchmark_version": "0.1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "corpus_summary": {
            "total_documents": len(catalog.documents),
            "active_documents": sum(1 for d in catalog.documents if d.is_effective_on(None)),
            "total_chunks": len(chunks),
            "total_retrieval_queries": len(ret_cases),
            "total_ontology_cases": len(ont_cases),
        },
        "backends": backend_summaries,
        "per_query_comparison": per_query_comparison,
    }
    comp_path = REPO_ROOT / "data/eval/eval_comparison_v0.json"
    _write_json(comp_path, comparison_payload)

    print("=== TỔNG HỢP BENCHMARK 3 CHỈ MỤC ===")
    for bid, info in backend_summaries.items():
        m = info["metrics"]
        print(
            f"- {bid:14} | chunks={info['indexed_chunks']}/{info['total_chunks']} | "
            f"size={info['index_file_size_kb']:6.1f} KB | cold={info['cold_load_ms']:6.2f} ms | "
            f"avg_q={info['avg_query_ms']:5.2f} ms | recall@5={m['source_recall_at_k']:.1%} | MRR={m['mrr']:.4f}"
        )
    print(f"Đã lưu báo cáo tổng hợp: {comp_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
