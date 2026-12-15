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

    embedder = GeminiBatchEmbedder(dimension=args.dimension)
    doc_stats = embedder.plan_dry_run([c.text for c in eligible_chunks], skipped_count=skipped_count)

    eval_path = Path(args.eval_file)
    q_items: list[dict] = []
    if eval_path.is_file():
        q_items = json.loads(eval_path.read_text(encoding="utf-8")).get("retrieval_queries", [])
    q_stats = embedder.plan_dry_run([q["query_text"] for q in q_items])

    total_reqs = doc_stats.requests_sent + q_stats.requests_sent
    print(
        f"[build_gemini_embeddings] eligible_chunks={doc_stats.eligible_items}, "
        f"skipped_non_public_chunks={doc_stats.skipped_private_items} (sources={skipped_sources}), "
        f"est_tokens={doc_stats.estimated_tokens + q_stats.estimated_tokens}, "
        f"requests={total_reqs}/1000 RPD ({total_reqs / 10:.1f}% Free Tier daily quota)"
    )

    if args.dry_run:
        return 0

    chunk_vecs, sent_doc = embedder.embed_texts(
        [c.text for c in eligible_chunks],
        task_type="RETRIEVAL_DOCUMENT",
    )
    out_npz = Path(args.out_npz)
    out_npz.parent.mkdir(parents=True, exist_ok=True)
    mat_fp16 = np.asarray(chunk_vecs, dtype=np.float16)
    np.savez_compressed(
        out_npz,
        chunk_ids=np.asarray([c.chunk_id for c in eligible_chunks]),
        vectors=mat_fp16,
    )

    if q_items:
        q_vecs, _ = embedder.embed_texts(
            [q["query_text"] for q in q_items],
            task_type="RETRIEVAL_QUERY",
        )
        out_q = Path(args.out_query_npz)
        out_q.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            out_q,
            query_ids=np.asarray([q["query_id"] for q in q_items]),
            vectors=np.asarray(q_vecs, dtype=np.float16),
        )

    manifest = {
        "index_version": "0.1.0",
        "model_name": GEMINI_EMBEDDING_MODEL,
        "dimension": int(args.dimension),
        "dtype": "float16",
        "num_chunks": len(eligible_chunks),
        "skipped_non_public_sources": skipped_sources,
        "chunks_sha256": _sha256_file(chunks_path),
        "compute_device": "google_ai_studio_free_tier",
        "requests_used": sent_doc,
    }
    Path(args.out_manifest).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[build_gemini_embeddings] Đã tạo {out_npz} ({mat_fp16.shape}) thành công.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
