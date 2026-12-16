"""Build BM25 index, run the full Data/Ontology/Retrieval evaluation suite, and emit reports."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from flight_baggage_agent.knowledge.evaluation.evaluator import (  # noqa: E402
    OntologyEvalCase,
    RetrievalEvalCase,
    evaluate_knowledge_stack,
)
from flight_baggage_agent.knowledge.metadata.schema import DocumentChunk, SourceCatalog  # noqa: E402
from flight_baggage_agent.knowledge.ontology.matcher import OntologyMatcher  # noqa: E402
from flight_baggage_agent.knowledge.retrieval.bm25_index import BM25Index  # noqa: E402
from flight_baggage_agent.knowledge.retrieval.retriever import KnowledgeRetriever  # noqa: E402
from flight_baggage_agent.knowledge.retrieval.vector_index import VectorIndex  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build BM25 index & chạy đánh giá Knowledge stack")
    parser.add_argument("--catalog", default=str(REPO_ROOT / "data/raw/catalog.json"))
    parser.add_argument("--chunks", default=str(REPO_ROOT / "data/processed/chunks.jsonl"))
    parser.add_argument("--ontology", default=str(REPO_ROOT / "data/processed/ontology/ontology_v0.json"))
    parser.add_argument("--bm25-out", default=str(REPO_ROOT / "data/indexes/bm25_v0.json"))
    parser.add_argument("--embeddings", default=str(REPO_ROOT / "data/indexes/embeddings_v0.npz"))
    parser.add_argument("--index-manifest", default=str(REPO_ROOT / "data/indexes/index_manifest.json"))
    parser.add_argument("--eval-file", default=str(REPO_ROOT / "data/eval/retrieval_queries_v0.json"))
    parser.add_argument("--query-vectors", default=str(REPO_ROOT / "data/eval/query_embeddings_v0.npz"))
    parser.add_argument("--report-out", default=str(REPO_ROOT / "data/eval/eval_report_v0.json"))
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args(argv)

    catalog = SourceCatalog.model_validate_json(Path(args.catalog).read_text(encoding="utf-8"))
    chunks = [
        DocumentChunk.model_validate(json.loads(line))
        for line in Path(args.chunks).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    bm25 = BM25Index.build(chunks)
    bm25.save(Path(args.bm25_out))

    vector_idx = VectorIndex.load(Path(args.embeddings), Path(args.index_manifest))
    ontology = OntologyMatcher.from_json(Path(args.ontology))
    retriever = KnowledgeRetriever(
        catalog=catalog,
        chunks=chunks,
        bm25_index=bm25,
        vector_index=vector_idx,
        ontology_matcher=ontology,
    )

    eval_data = json.loads(Path(args.eval_file).read_text(encoding="utf-8"))
    ret_cases = [RetrievalEvalCase.model_validate(x) for x in eval_data.get("retrieval_queries", [])]
    ont_cases = [OntologyEvalCase.model_validate(x) for x in eval_data.get("ontology_cases", [])]

    q_vec_path = Path(args.query_vectors)
    metrics = evaluate_knowledge_stack(
        repo_root=REPO_ROOT,
        catalog=catalog,
        chunks=chunks,
        retriever=retriever,
        retrieval_cases=ret_cases,
        ontology_matcher=ontology,
        ontology_cases=ont_cases,
        top_k=args.top_k,
        query_vectors_path=q_vec_path if q_vec_path.is_file() else None,
        verify_files_on_disk=True,
    )

    report_out = Path(args.report_out)
    report_out.parent.mkdir(parents=True, exist_ok=True)
    report_out.write_text(
        json.dumps(metrics.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    if vector_idx.is_available:
        model_label = vector_idx.model_name or "Dense Vector"
        mode = f"Hybrid (BM25 + {model_label})"
    else:
        mode = "BM25 + Ontology (Local)"
    print(f"=== Kết quả Đánh giá [{mode}] ===")
    print(f"  metadata_completeness_rate : {metrics.metadata_completeness_rate:.1%}")
    print(f"  valid_locator_rate         : {metrics.valid_locator_rate:.1%}")
    print(f"  source_recall@{metrics.top_k}             : {metrics.source_recall_at_k:.1%}")
    print(f"  MRR                        : {metrics.mrr:.4f}")
    print(f"  ontology_mapping_accuracy  : {metrics.ontology_mapping_accuracy:.1%}")
    print(f"  cross_baggage_leak_rate    : {metrics.cross_baggage_leak_rate:.1%}")
    print(f"  outdated_doc_filter_rate   : {metrics.outdated_doc_filter_rate:.1%}")
    if metrics.failed_queries:
        print(f"  failed_queries ({len(metrics.failed_queries)}): {metrics.failed_queries}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
