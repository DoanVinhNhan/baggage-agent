"""Integration tests for Stage 4: Hybrid retrieval, hard filters, and evaluation suite."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np

from flight_baggage_agent.knowledge.evaluation.evaluator import (
    OntologyEvalCase,
    RetrievalEvalCase,
    evaluate_knowledge_stack,
)
from flight_baggage_agent.knowledge.metadata.schema import (
    BaggageScope,
    DocumentChunk,
    SourceCatalog,
)
from flight_baggage_agent.knowledge.ontology.matcher import OntologyMatcher
from flight_baggage_agent.knowledge.retrieval.bm25_index import BM25Index
from flight_baggage_agent.knowledge.retrieval.retriever import (
    KnowledgeRetriever,
    RetrievalQuery,
)
from flight_baggage_agent.knowledge.retrieval.vector_index import VectorIndex

REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_real_retriever() -> KnowledgeRetriever:
    gemini_emb = REPO_ROOT / "data" / "indexes" / "embeddings_gemini_v0.npz"
    gemini_manifest = REPO_ROOT / "data" / "indexes" / "index_manifest_gemini.json"
    backup_emb = REPO_ROOT / "data" / "indexes" / "embeddings_v0.npz"
    backup_manifest = REPO_ROOT / "data" / "indexes" / "index_manifest.json"
    if gemini_emb.is_file() and gemini_manifest.is_file():
        emb_path, manifest_path = gemini_emb, gemini_manifest
    else:
        emb_path, manifest_path = backup_emb, backup_manifest
    return KnowledgeRetriever.from_paths(
        catalog_path=REPO_ROOT / "data" / "raw" / "catalog.json",
        chunks_path=REPO_ROOT / "data" / "processed" / "chunks.jsonl",
        bm25_path=REPO_ROOT / "data" / "indexes" / "bm25_v0.json",
        embeddings_path=emb_path if emb_path.is_file() else None,
        index_manifest_path=manifest_path if manifest_path.is_file() else None,
        ontology_path=REPO_ROOT / "data" / "processed" / "ontology" / "ontology_v0.json",
    )


def _load_synthetic_fixture() -> tuple[SourceCatalog, list[DocumentChunk]]:
    raw = json.loads(
        (REPO_ROOT / "tests" / "fixtures" / "knowledge" / "synthetic_policy_corpus.json").read_text(
            encoding="utf-8"
        )
    )
    catalog = SourceCatalog.model_validate(raw["catalog"])
    chunks = [DocumentChunk.model_validate(c) for c in raw["chunks"]]
    return catalog, chunks


def test_real_corpus_retrieval_and_superseded_filtering() -> None:
    retriever = _load_real_retriever()
    ontology = OntologyMatcher.from_json(
        REPO_ROOT / "data" / "processed" / "ontology" / "ontology_v0.json"
    )
    eval_data = json.loads(
        (REPO_ROOT / "data" / "eval" / "retrieval_queries_v0.json").read_text(encoding="utf-8")
    )
    # Retain all passenger queries. The historical plan and infrastructure
    # questions exercise exclusion instead of scoring removed sources as hits.
    ret_cases, excluded = [], []
    for row in eval_data["retrieval_queries"]:
        case = RetrievalEvalCase.model_validate(row)
        if all(sid.startswith(("infra-", "proj-")) for sid in case.expected_source_ids):
            excluded.append(case)
            assert set(case.expected_source_ids).isdisjoint(retriever.docs_by_id)
            response = retriever.retrieve(
                RetrievalQuery(
                    query_text=case.query_text, doc_categories=case.doc_categories, level="auto"
                )
            )
            assert not any(
                h.document.source_id.startswith(("infra-", "proj-")) for h in response.hits
            )
        else:
            assert set(case.expected_source_ids) & retriever.docs_by_id.keys()
            ret_cases.append(case)
    assert len(ret_cases) >= 19
    assert len(excluded) == 7
    ont_cases = [OntologyEvalCase.model_validate(x) for x in eval_data["ontology_cases"]]

    q_gemini_vec = REPO_ROOT / "data" / "eval" / "query_embeddings_gemini_v0.npz"
    q_backup_vec = REPO_ROOT / "data" / "eval" / "query_embeddings_v0.npz"
    q_vec_path = (
        q_gemini_vec
        if (retriever.vector.model_name == "gemini-embedding-001" and q_gemini_vec.is_file())
        else q_backup_vec
    )
    metrics = evaluate_knowledge_stack(
        repo_root=REPO_ROOT,
        catalog=retriever.catalog,
        chunks=retriever.chunks,
        retriever=retriever,
        retrieval_cases=ret_cases,
        ontology_matcher=ontology,
        ontology_cases=ont_cases,
        top_k=5,
        query_vectors_path=q_vec_path if q_vec_path.is_file() else None,
        verify_files_on_disk=True,
    )
    assert metrics.metadata_completeness_rate == 1.0
    assert metrics.valid_locator_rate == 1.0
    assert metrics.source_recall_at_k >= 0.85
    assert metrics.ontology_mapping_accuracy == 1.0
    assert metrics.cross_baggage_leak_rate == 0.0
    assert metrics.outdated_doc_filter_rate == 1.0

    # Verify Contract v0 Source compatibility on a returned hit
    resp = retriever.retrieve(RetrievalQuery(query_text="pin dự phòng 20000mAh", top_k=3))
    assert resp.hits
    src = resp.hits[0].contract_source
    assert {"source_id", "title", "publisher", "version", "locator"}.issubset(src.keys())
    assert "infra-broker-guide-legacy" not in retriever.docs_by_id
    assert not any(h.document.source_id.startswith(("infra-", "proj-")) for h in resp.hits)


def test_strict_cabin_checked_carrier_and_temporal_isolation_on_fixture() -> None:
    catalog, chunks = _load_synthetic_fixture()
    ontology = OntologyMatcher.from_json(
        REPO_ROOT / "data" / "processed" / "ontology" / "ontology_v0.json"
    )
    retriever = KnowledgeRetriever(
        catalog=catalog,
        chunks=chunks,
        bm25_index=BM25Index.build(chunks),
        ontology_matcher=ontology,
    )

    # 1. Cabin query must NEVER leak checked-only chunk, and for carrier=VN must exclude VJ
    cabin_vn = retriever.retrieve(
        RetrievalQuery(
            query_text="sac du phong",
            baggage_type=BaggageScope.CABIN,
            carrier="VN",
            flight_date=date(2026, 12, 20),
            top_k=5,
        )
    )
    returned_ids = [h.chunk.chunk_id for h in cabin_vn.hits]
    assert "syn-checked-pb-01" not in returned_ids
    assert "syn-vj-cabin-01" not in returned_ids
    assert "syn-exp-01" not in returned_ids
    assert "syn-cabin-pb-01" in returned_ids
    assert "syn-vna-cabin-01" in returned_ids
    assert cabin_vn.has_multi_tier_sources is True
    assert cabin_vn.conflict_warning is not None
    assert "syn-expired-2019" in cabin_vn.filtered_outdated_sources

    # 2. Checked query must NEVER leak cabin-only chunks
    checked_vn = retriever.retrieve(
        RetrievalQuery(
            query_text="pin dự phòng",
            baggage_type=BaggageScope.CHECKED,
            carrier="VN",
            flight_date=date(2026, 12, 20),
            top_k=5,
        )
    )
    assert [h.chunk.chunk_id for h in checked_vn.hits] == ["syn-checked-pb-01"]


def test_hybrid_rrf_with_colab_npz_vector_index(tmp_path: Path) -> None:
    catalog, chunks = _load_synthetic_fixture()
    # Create a mock embeddings_v0.npz (identical format to colab_gpu_job.py)
    npz_path = tmp_path / "embeddings_v0.npz"
    manifest_path = tmp_path / "index_manifest.json"
    chunk_ids = [c.chunk_id for c in chunks]
    # Give syn-vna-cabin-01 strong alignment with query vector [1, 0, 0, 0]
    vecs = np.asarray(
        [
            [0.6, 0.8, 0.0, 0.0],  # syn-cabin-pb-01
            [0.0, 0.0, 1.0, 0.0],  # syn-checked-pb-01
            [1.0, 0.0, 0.0, 0.0],  # syn-vna-cabin-01
            [0.2, 0.0, 0.0, 0.9],  # syn-vj-cabin-01
            [0.9, 0.0, 0.0, 0.0],  # syn-exp-01 (expired -> still filtered by metadata!)
        ],
        dtype=np.float16,
    )
    np.savez_compressed(npz_path, chunk_ids=np.asarray(chunk_ids), vectors=vecs)
    manifest_path.write_text('{"model_name": "BAAI/bge-m3"}', encoding="utf-8")

    vector_idx = VectorIndex.load(npz_path, manifest_path)
    assert vector_idx.is_available
    retriever = KnowledgeRetriever(
        catalog=catalog,
        chunks=chunks,
        bm25_index=BM25Index.build(chunks),
        vector_index=vector_idx,
    )

    resp = retriever.retrieve(
        RetrievalQuery(
            query_text="sạc thiết bị trên tàu bay Vietnam Airlines",
            baggage_type=BaggageScope.CABIN,
            carrier="VN",
            query_vector=[1.0, 0.0, 0.0, 0.0],
            top_k=5,
        )
    )
    hit_ids = [h.chunk.chunk_id for h in resp.hits]
    assert "syn-exp-01" not in hit_ids  # Expired doc still filtered out!
    assert "syn-checked-pb-01" not in hit_ids
    assert resp.hits[0].chunk.chunk_id == "syn-vna-cabin-01"
    assert resp.hits[0].vector_score > 0.99


def test_rerank_only_eligible_text_before_top_k_and_fallback() -> None:
    from unittest.mock import Mock

    import httpx

    from flight_baggage_agent.knowledge.retrieval.openrouter_reranker import OpenRouterReranker

    catalog, chunks = _load_synthetic_fixture()
    retriever = KnowledgeRetriever(catalog=catalog, chunks=chunks)
    query = RetrievalQuery(
        query_text="sac du phong", carrier="VN", baggage_type=BaggageScope.CABIN,
        flight_date=date(2026, 12, 20), top_k=1,
    )
    initial = retriever.retrieve(query.model_copy(update={"top_k": 2}))
    a, b = initial.hits
    assert {a.chunk.chunk_id, b.chunk.chunk_id} == {"syn-cabin-pb-01", "syn-vna-cabin-01"}
    http = Mock(side_effect=[
        httpx.Response(200, json={"results": [
            {"index": 1, "relevance_score": 0.99}, {"index": 0, "relevance_score": 0.1}
        ]}),
        httpx.Response(429),
    ])
    retriever.reranker = OpenRouterReranker(api_key="test", candidates=2, http_post=http)
    best = retriever.retrieve(query)
    payload = http.call_args.args[2]
    assert payload["documents"] == [a.chunk.text, b.chunk.text]
    assert len(best.hits) == 1 and best.hits[0].chunk == b.chunk
    assert best.hits[0].rerank_score == 0.99 and not best.has_multi_tier_sources
    fallback = retriever.retrieve(query)
    assert fallback.hits == [a] and fallback.rerank_error == "http_429"
    assert "syn-expired-2019" in fallback.filtered_outdated_sources
    retriever.retrieve(query.model_copy(update={"query_text": "zzzzzzzz"}))
    assert http.call_count == 2
