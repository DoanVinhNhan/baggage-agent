"""Build BM25 locally and optionally embed public navigation entries with OpenRouter."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import httpx
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts/data"))
import build_document_guides as guides  # noqa: E402
from flight_baggage_agent.knowledge.retrieval.bm25_index import (
    BM25Index,
    content_hash,
)  # noqa: E402
from flight_baggage_agent.knowledge.retrieval.navigation import LEVELS, Navigation  # noqa: E402
from flight_baggage_agent.knowledge.retrieval.openrouter_encoder import (
    OpenRouterEncoder,
)  # noqa: E402

INDEXES = ROOT / "data/indexes"


def collect():
    pages = guides.load_pages(ROOT)
    sources = guides.load_sources(ROOT, pages)
    folder = ROOT / "data/processed/document_guides"
    docs, chunks = {}, []
    for doc, group in sources:
        guide = json.loads((folder / f"{doc.source_id}.json").read_bytes())
        guides.verify(doc, group, guide, pages)
        docs[doc.source_id] = doc
        chunks.extend(group)
    return Navigation(docs, chunks, folder)


def save_vectors(path, keys, hashes, matrix, model):
    temp = path.with_suffix(".tmp.npz")
    np.savez_compressed(
        temp,
        chunk_ids=np.asarray(keys),
        text_hashes=np.asarray(hashes),
        model_name=np.asarray(model),
        vectors=matrix,
    )
    temp.replace(path)


def cached(path, model, dimension):
    if not path.is_file():
        return {}
    with np.load(path, allow_pickle=False) as old:
        if "model_name" not in old or str(old["model_name"]) != model:
            return {}
        matrix = old["vectors"]
        if matrix.shape != (len(old["text_hashes"]), dimension):
            return {}
        return {
            str(key): vec
            for key, vec in zip(old["text_hashes"], matrix)
            if np.isfinite(vec).all() and np.any(vec)
        }


def embed(items, encoder, folder, *, batch_size=32):
    path = folder / "embeddings_openrouter.npz"
    partial = folder / ".embeddings_openrouter.partial.npz"
    keys = [k for k, _ in items]
    if len(keys) != len(set(keys)):
        raise ValueError("Mã tài liệu, đề mục hoặc đoạn bị trùng.")
    hashes = [hashlib.sha256(text.encode()).hexdigest() for _, text in items]
    cache = cached(path, encoder.model_name, encoder.dimension)
    resumed = cached(partial, encoder.model_name, encoder.dimension)
    cache.update(resumed)
    pending = {h: text for h, (_, text) in zip(hashes, items) if h not in cache}
    todo = list(pending)
    print(f"{len(todo)} văn bản cần tạo vector, {len(keys) - len(todo)} dùng lại.", flush=True)
    for start in range(0, len(todo), batch_size):
        batch = todo[start : start + batch_size]
        for attempt in range(3):
            try:
                matrix = encoder.encode_batch([pending[h] for h in batch])
                break
            except (httpx.TransportError, ValueError) as exc:
                print(
                    type(exc).__name__,
                    str(exc)[:85] if isinstance(exc, ValueError) else "",
                    flush=True,
                )
                if attempt == 2 or any(str(n) in str(exc) for n in (400, 401, 402, 403, 404)):
                    raise
                time.sleep(2 ** (attempt + 1))
        cache.update(zip(batch, matrix.astype(np.float16)))
        stop = start + len(batch)
        if stop == len(todo) or start == 0 or (start // batch_size + 1) % 4 == 0:
            saved = list(resumed) + todo[:stop]
            save_vectors(
                partial, saved, saved, np.stack([cache[h] for h in saved]), encoder.model_name
            )
            print(f"Đã tạo {stop}/{len(todo)} vector.", flush=True)
    unchanged = False
    if not todo and path.is_file() and not partial.exists():
        with np.load(path, allow_pickle=False) as old:
            unchanged = old["chunk_ids"].tolist() == keys and old["text_hashes"].tolist() == hashes
    if not unchanged:
        save_vectors(path, keys, hashes, np.stack([cache[h] for h in hashes]), encoder.model_name)
    partial.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Tạo chỉ mục tài liệu, đề mục và đoạn.")
    parser.add_argument(
        "--embed", action="store_true", help="Tạo thêm vector qua OpenRouter, có tính phí."
    )
    parser.add_argument("--batch-size", type=int, choices=range(1, 65), default=32)
    args = parser.parse_args()
    nav = collect()
    INDEXES.mkdir(parents=True, exist_ok=True)
    items, counts, fingerprints = [], {}, {}
    for level in LEVELS:
        rows = nav.texts(level)
        counts[level] = len(rows)
        fingerprints[level] = content_hash(rows)
        name = "bm25_v0.json" if level == "chunk" else f"bm25_{level}.json"
        tmp = INDEXES / (name + ".tmp")
        BM25Index.build_texts(rows).save(tmp)
        tmp.replace(INDEXES / name)
        items.extend(rows)
        print(f"BM25 {level} = {len(rows)}", flush=True)
    if args.embed:
        encoder = OpenRouterEncoder()
        embed(items, encoder, INDEXES, batch_size=args.batch_size)
        manifest = {
            "index_version": "1.0.0",
            "model_name": encoder.model_name,
            "dimension": encoder.dimension,
            "dtype": "float16",
            "counts": counts,
            "content_sha256": fingerprints,
            "npz_sha256": hashlib.sha256(
                (INDEXES / "embeddings_openrouter.npz").read_bytes()
            ).hexdigest(),
        }
        tmp = INDEXES / "index_manifest_openrouter.tmp"
        tmp.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        tmp.replace(INDEXES / "index_manifest_openrouter.json")
        print(f"{encoder.requests_sent} yêu cầu, {encoder.tokens} token, {encoder.cost:.6f} USD.")


if __name__ == "__main__":
    main()
