"""Build $0 Gemini Free Tier dense embeddings (gemini-embedding-001, 768d) for public chunks.

Keeps Colab Pro BAAI/bge-m3 artifacts (``embeddings_v0.npz``) intact as an offline/private
backup by writing Gemini vectors to separate files:
- ``data/indexes/embeddings_gemini_v0.npz``
- ``data/indexes/index_manifest_gemini.json``
- ``data/eval/query_embeddings_gemini_v0.npz``
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from flight_baggage_agent.knowledge.metadata.schema import DocumentChunk, SourceCatalog  # noqa: E402
from flight_baggage_agent.knowledge.retrieval.query_encoder import (  # noqa: E402
    DEFAULT_GEMINI_DIM,
    GEMINI_EMBEDDING_MODEL,
    GeminiBatchEmbedder,
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def compute_text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_reusable_embeddings(
    npz_path: Path,
    manifest_path: Path | None,
    *,
    expected_model: str,
    expected_dim: int,
    id_key: str = "chunk_ids",
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """Load cached float32 vectors indexed by text_hash and id if model/dim match."""
    if not npz_path.is_file():
        return {}, {}
    if manifest_path is not None and manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("model_name") != expected_model or int(manifest.get("dimension", -1)) != expected_dim:
            return {}, {}

    by_hash: dict[str, np.ndarray] = {}
    by_id: dict[str, np.ndarray] = {}
    with np.load(npz_path, allow_pickle=False) as data:
        if id_key not in data or "vectors" not in data:
            return {}, {}
        vectors = np.asarray(data["vectors"], dtype=np.float32)
        if vectors.ndim != 2 or vectors.shape[1] != expected_dim:
            return {}, {}
        ids = [str(x) for x in data[id_key].tolist()]
        hashes = [str(x) for x in data["text_hashes"].tolist()] if "text_hashes" in data else []
        for idx, item_id in enumerate(ids):
            vec = vectors[idx]
            by_id[item_id] = vec
            if idx < len(hashes) and hashes[idx]:
                by_hash[hashes[idx]] = vec
    return by_hash, by_id


def build_incremental_vectors(
    items: list[tuple[str, str]],
    *,
    cached_by_hash: dict[str, np.ndarray],
    cached_by_id: dict[str, np.ndarray],
    embedder: Any,
    task_type: str,
    dimension: int,
) -> tuple[np.ndarray, list[str], int, int, int]:
    """Reuse cached vectors by sha256(text) or item_id; embed only new/modified items."""
    text_hashes = [compute_text_hash(text) for _, text in items]
    resolved: list[np.ndarray | None] = [None] * len(items)
    missing_indices: list[int] = []
    missing_texts: list[str] = []

    reused_count = 0
    for idx, (item_id, text) in enumerate(items):
        th = text_hashes[idx]
        cached_vec = cached_by_hash.get(th)
        if cached_vec is None:
            cached_vec = cached_by_id.get(item_id)
        if cached_vec is not None and cached_vec.shape == (dimension,):
            resolved[idx] = cached_vec
            reused_count += 1
        else:
            missing_indices.append(idx)
            missing_texts.append(text)

    requests_used = 0
    if missing_texts:
        new_vecs, requests_used = embedder.embed_texts(missing_texts, task_type=task_type)
        for pos, orig_idx in enumerate(missing_indices):
            resolved[orig_idx] = np.asarray(new_vecs[pos], dtype=np.float32)

    if not items:
        return np.zeros((0, dimension), dtype=np.float16), [], 0, 0, 0

    mat_fp16 = np.vstack([v for v in resolved if v is not None]).astype(np.float16)
    return mat_fp16, text_hashes, reused_count, len(missing_texts), requests_used


def main(argv: list[str] | None = None) -> int:
    load_dotenv(REPO_ROOT / ".env", override=False)

    parser = argparse.ArgumentParser(
        description="Build $0 Gemini Free Tier embeddings (768d) với PrivacyGuard & rate-limit an toàn"
    )
    parser.add_argument("--catalog", default=str(REPO_ROOT / "data/raw/catalog.json"))
    parser.add_argument("--chunks", default=str(REPO_ROOT / "data/processed/chunks.jsonl"))
    parser.add_argument("--eval-file", default=str(REPO_ROOT / "data/eval/retrieval_queries_v0.json"))
    parser.add_argument("--out-npz", default=str(REPO_ROOT / "data/indexes/embeddings_gemini_v0.npz"))
    parser.add_argument("--out-manifest", default=str(REPO_ROOT / "data/indexes/index_manifest_gemini.json"))
    parser.add_argument("--out-query-npz", default=str(REPO_ROOT / "data/eval/query_embeddings_gemini_v0.npz"))
    parser.add_argument("--dimension", type=int, default=DEFAULT_GEMINI_DIM)
    parser.add_argument("--force-rebuild", action="store_true", help="Bỏ qua cache incremental và embed lại toàn bộ")
    parser.add_argument("--dry-run", action="store_true", help="Ước lượng token & request trên Free Tier, không gọi API")
    args = parser.parse_args(argv)

    catalog = SourceCatalog.model_validate_json(Path(args.catalog).read_text(encoding="utf-8"))
    chunks_path = Path(args.chunks)
    chunks = [
        DocumentChunk.model_validate(json.loads(line))
        for line in chunks_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    docs_by_id = catalog.by_id()
    eligible_chunks, skipped_sources = GeminiBatchEmbedder.filter_public_chunks(chunks, docs_by_id)
    skipped_count = len(chunks) - len(eligible_chunks)

    out_npz = Path(args.out_npz)
    out_manifest = Path(args.out_manifest)
    out_q = Path(args.out_query_npz)

    cached_c_hash: dict[str, np.ndarray] = {}
    cached_c_id: dict[str, np.ndarray] = {}
    cached_q_hash: dict[str, np.ndarray] = {}
    cached_q_id: dict[str, np.ndarray] = {}
    if not args.force_rebuild:
        cached_c_hash, cached_c_id = load_reusable_embeddings(
            out_npz,
            out_manifest,
            expected_model=GEMINI_EMBEDDING_MODEL,
            expected_dim=args.dimension,
            id_key="chunk_ids",
        )
        cached_q_hash, cached_q_id = load_reusable_embeddings(
            out_q,
            out_manifest,
            expected_model=GEMINI_EMBEDDING_MODEL,
            expected_dim=args.dimension,
            id_key="query_ids",
        )

    eval_path = Path(args.eval_file)
    q_items: list[dict] = []
    if eval_path.is_file():
        q_items = json.loads(eval_path.read_text(encoding="utf-8")).get("retrieval_queries", [])

    missing_chunks = [
        c
        for c in eligible_chunks
        if compute_text_hash(c.text) not in cached_c_hash and c.chunk_id not in cached_c_id
    ]
    missing_queries = [
        q
        for q in q_items
        if compute_text_hash(q["query_text"]) not in cached_q_hash and q["query_id"] not in cached_q_id
    ]

    embedder = GeminiBatchEmbedder(dimension=args.dimension)
    doc_stats = embedder.plan_dry_run([c.text for c in missing_chunks], skipped_count=skipped_count)
    q_stats = embedder.plan_dry_run([q["query_text"] for q in missing_queries])

    total_reqs = doc_stats.requests_sent + q_stats.requests_sent
    reused_chunks_est = len(eligible_chunks) - len(missing_chunks)
    print(
        f"[build_gemini_embeddings] eligible_chunks={len(eligible_chunks)} "
        f"(reused={reused_chunks_est}, to_embed={len(missing_chunks)}), "
        f"skipped_non_public={skipped_count} (sources={skipped_sources}), "
        f"est_tokens={doc_stats.estimated_tokens + q_stats.estimated_tokens}, "
        f"requests={total_reqs}/1000 RPD ({total_reqs / 10:.1f}% Free Tier daily quota)"
    )

    if args.dry_run:
        return 0

    mat_fp16, chunk_hashes, reused_chunks, newly_embedded, sent_doc = build_incremental_vectors(
        [(c.chunk_id, c.text) for c in eligible_chunks],
        cached_by_hash=cached_c_hash,
        cached_by_id=cached_c_id,
        embedder=embedder,
        task_type="RETRIEVAL_DOCUMENT",
        dimension=args.dimension,
    )
    out_npz.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out_npz,
        chunk_ids=np.asarray([c.chunk_id for c in eligible_chunks]),
        text_hashes=np.asarray(chunk_hashes),
        vectors=mat_fp16,
    )

    sent_q = 0
    if q_items:
        q_fp16, q_hashes, reused_q, new_q, sent_q = build_incremental_vectors(
            [(q["query_id"], q["query_text"]) for q in q_items],
            cached_by_hash=cached_q_hash,
            cached_by_id=cached_q_id,
            embedder=embedder,
            task_type="RETRIEVAL_QUERY",
            dimension=args.dimension,
        )
        out_q.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            out_q,
            query_ids=np.asarray([q["query_id"] for q in q_items]),
            text_hashes=np.asarray(q_hashes),
            vectors=q_fp16,
        )
        print(f"[build_gemini_embeddings] queries: reused={reused_q}, newly_embedded={new_q}, requests={sent_q}")

    manifest = {
        "index_version": "0.2.0",
        "model_name": GEMINI_EMBEDDING_MODEL,
        "dimension": int(args.dimension),
        "dtype": "float16",
        "num_chunks": len(eligible_chunks),
        "reused_chunks": reused_chunks,
        "newly_embedded_chunks": newly_embedded,
        "skipped_non_public_sources": skipped_sources,
        "chunks_sha256": _sha256_file(chunks_path),
        "compute_device": "google_ai_studio_free_tier",
        "requests_used": sent_doc + sent_q,
    }
    out_manifest.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"[build_gemini_embeddings] Đã cập nhật {out_npz} ({mat_fp16.shape}) "
        f"(reused={reused_chunks}, newly_embedded={newly_embedded}, requests={sent_doc + sent_q})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
