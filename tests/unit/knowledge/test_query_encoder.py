"""Unit tests for $0 GeminiQueryEncoder, GeminiBatchEmbedder, and BM25 fallback guarantees."""

from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from flight_baggage_agent.knowledge.metadata.schema import (
    ApplicabilityScope,
    AuthorityTier,
    BaggageScope,
    DocCategory,
    DocumentChunk,
    SourceCatalog,
    SourceDocumentMetadata,
    UsageRights,
    VerificationStatus,
)
from flight_baggage_agent.knowledge.retrieval.bm25_index import BM25Index
from flight_baggage_agent.knowledge.retrieval.query_encoder import (
    GEMINI_EMBEDDING_MODEL,
    GeminiBatchEmbedder,
    GeminiQueryEncoder,
)
from flight_baggage_agent.knowledge.retrieval.retriever import (
    KnowledgeRetriever,
    RetrievalQuery,
)
from flight_baggage_agent.knowledge.retrieval.vector_index import VectorIndex

REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_fixture() -> tuple[SourceCatalog, list[DocumentChunk]]:
    raw = json.loads(
        (REPO_ROOT / "tests" / "fixtures" / "knowledge" / "synthetic_policy_corpus.json").read_text(
            encoding="utf-8"
        )
    )
    return SourceCatalog.model_validate(raw["catalog"]), [
        DocumentChunk.model_validate(c) for c in raw["chunks"]
    ]


def test_gemini_query_encoder_header_auth_normalization_and_lru_cache() -> None:
    calls: list[tuple[str, dict[str, str], dict[str, Any]]] = []

    def fake_post(url: str, headers: dict[str, str], payload: dict[str, Any], _timeout: float) -> httpx.Response:
        calls.append((url, headers, payload))
        return httpx.Response(200, json={"embedding": {"values": [3.0, 4.0, 0.0, 0.0]}})

    encoder = GeminiQueryEncoder(
        api_key="dummy-test-key",
        dimension=4,
        cache_size=4,
        http_post=fake_post,
    )

    v1 = encoder.encode_query("Pin dự phòng 100Wh")
    assert v1 is not None
    assert math.isclose(math.sqrt(sum(x * x for x in v1)), 1.0, rel_tol=1e-6)
    assert len(calls) == 1
    url, headers, payload = calls[0]
    # Security invariant: API key must be in header only, NEVER in query string.
    assert "dummy-test-key" not in url
    assert headers.get("x-goog-api-key") == "dummy-test-key"
    assert payload["taskType"] == "RETRIEVAL_QUERY"
    assert payload["outputDimensionality"] == 4

    # Repeated normalized query hits LRU cache without issuing another HTTP call.
    v2 = encoder.encode_query("  pin   dự phòng 100Wh ")
    assert v2 == v1
    assert len(calls) == 1


def test_gemini_query_encoder_returns_none_safely_on_429_or_missing_key() -> None:
    no_key = GeminiQueryEncoder(api_key="", dimension=4)
    assert no_key.encode_query("pin dự phòng") is None

    def rate_limited(_url: str, _h: dict[str, str], _p: dict[str, Any], _t: float) -> httpx.Response:
        return httpx.Response(429, json={"error": {"status": "RESOURCE_EXHAUSTED"}})

    limited = GeminiQueryEncoder(api_key="dummy", dimension=4, http_post=rate_limited)
    assert limited.encode_query("pin dự phòng") is None


def test_retriever_hybrid_with_query_encoder_and_graceful_bm25_fallback() -> None:
    catalog, chunks = _load_fixture()
    chunk_ids = [c.chunk_id for c in chunks]
    vecs = np.asarray(
        [
            [0.6, 0.8, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
            [1.0, 0.0, 0.0, 0.0],  # syn-vna-cabin-01
            [0.2, 0.0, 0.0, 0.9],
            [0.9, 0.0, 0.0, 0.0],
        ],
        dtype=np.float16,
    )

    # 1. Matching Gemini model + dimension -> hybrid mode active
    gemini_idx = VectorIndex(
        chunk_ids=chunk_ids,
        vectors=vecs,
        manifest={"model_name": GEMINI_EMBEDDING_MODEL},
    )
    ok_encoder = GeminiQueryEncoder(
        api_key="dummy",
        dimension=4,
        http_post=lambda _u, _h, _p, _t: httpx.Response(200, json={"embedding": {"values": [1.0, 0.0, 0.0, 0.0]}}),
    )
    retriever_ok = KnowledgeRetriever(
        catalog=catalog,
        chunks=chunks,
        bm25_index=BM25Index.build(chunks),
        vector_index=gemini_idx,
        query_encoder=ok_encoder,
    )
    res_hybrid = retriever_ok.retrieve(
        RetrievalQuery(
            query_text="sạc thiết bị trên tàu bay Vietnam Airlines",
            baggage_type=BaggageScope.CABIN,
            carrier="VN",
            top_k=5,
        )
    )
    assert res_hybrid.retrieval_mode == "hybrid"
    assert res_hybrid.fallback_reason is None
    assert res_hybrid.hits[0].chunk.chunk_id == "syn-vna-cabin-01"

    # 2. Encoder hits HTTP 429 -> seamless bm25_fallback without throwing
    err_encoder = GeminiQueryEncoder(
        api_key="dummy",
        dimension=4,
        http_post=lambda _u, _h, _p, _t: httpx.Response(429, json={"error": "rate limit"}),
    )
    retriever_429 = KnowledgeRetriever(
        catalog=catalog,
        chunks=chunks,
        bm25_index=BM25Index.build(chunks),
        vector_index=gemini_idx,
        query_encoder=err_encoder,
    )
    res_429 = retriever_429.retrieve(
        RetrievalQuery(
            query_text="pin dự phòng xách tay",
            baggage_type=BaggageScope.CABIN,
            carrier="VN",
            top_k=5,
        )
    )
    assert res_429.retrieval_mode == "bm25_fallback"
    assert res_429.fallback_reason == "query_encoder_unavailable"
    assert res_429.hits

    # 3. Model mismatch (Colab BAAI/bge-m3 index + Gemini encoder) -> safe bm25_fallback
    bge_idx = VectorIndex(
        chunk_ids=chunk_ids,
        vectors=vecs,
        manifest={"model_name": "BAAI/bge-m3"},
    )
    retriever_mismatch = KnowledgeRetriever(
        catalog=catalog,
        chunks=chunks,
        bm25_index=BM25Index.build(chunks),
        vector_index=bge_idx,
        query_encoder=ok_encoder,
    )
    res_mismatch = retriever_mismatch.retrieve(
        RetrievalQuery(query_text="pin dự phòng", baggage_type=BaggageScope.CABIN, top_k=5)
    )
    assert res_mismatch.retrieval_mode == "bm25_fallback"
    assert res_mismatch.fallback_reason == "vector_model_mismatch"


def test_gemini_batch_embedder_privacy_guard_and_429_retry() -> None:
    pub_doc = SourceDocumentMetadata(
        source_id="pub-doc",
        title="Công khai",
        publisher="CAAV",
        doc_category=DocCategory.NATIONAL_LAW_SECURITY,
        authority_tier=AuthorityTier.MANDATORY_REGULATION,
        scope=ApplicabilityScope(countries=["VN"]),
        collected_date=date(2026, 12, 15),
        version="1.0",
        file_path="data/raw/pub.pdf",
        sha256="a" * 64,
        usage_rights=UsageRights.PUBLIC,
        verification_status=VerificationStatus.VERIFIED,
    )
    priv_doc = pub_doc.model_copy(
        update={
            "source_id": "priv-doc",
            "usage_rights": UsageRights.INTERNAL_NON_SECRET,
            "sha256": "b" * 64,
        }
    )
    _, chunks = _load_fixture()
    pub_chunk = chunks[0].model_copy(update={"chunk_id": "c-pub", "source_id": "pub-doc"})
    priv_chunk = chunks[1].model_copy(update={"chunk_id": "c-priv", "source_id": "priv-doc"})

    eligible, skipped = GeminiBatchEmbedder.filter_public_chunks(
        [pub_chunk, priv_chunk],
        {"pub-doc": pub_doc, "priv-doc": priv_doc},
    )
    assert [c.chunk_id for c in eligible] == ["c-pub"]
    assert skipped == ["priv-doc"]

    attempts = 0

    def fake_batch_post(_u: str, _h: dict[str, str], payload: dict[str, Any], _t: float) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, json={"error": "quota"})
        reqs = payload["requests"]
        return httpx.Response(
            200,
            json={"embeddings": [{"values": [1.0, 0.0, 0.0, 0.0]} for _ in reqs]},
        )

    embedder = GeminiBatchEmbedder(
        api_key="dummy",
        dimension=4,
        http_post=fake_batch_post,
        sleep_fn=lambda _s: None,
    )
    vecs, req_count = embedder.embed_texts([pub_chunk.text], task_type="RETRIEVAL_DOCUMENT")
    assert attempts == 2
    assert req_count == 1
    assert len(vecs) == 1 and len(vecs[0]) == 4
