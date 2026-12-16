"""Self-contained GPU worker executed inside a Google Colab Pro VM.

Offloads heavy ML & batch tasks from Huy's local PC:
1. Optional PDF ingestion inside the Colab VM.
2. FP16 Dense Embedding generation using ``BAAI/bge-m3`` on Colab GPU (L4/T4).
3. Batch dense/hybrid retrieval evaluation.

Writes compact outputs (``embeddings_v0.npz``, ``index_manifest.json``,
``colab_eval_report.json``) ready to be pulled back via ``colab download``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def _encode_with_oom_backoff(model, torch_mod, texts: list[str], batch_size: int):
    """Encode texts cleanly, halving batch_size and clearing CUDA cache on OOM."""
    if hasattr(model, "max_seq_length"):
        model.max_seq_length = min(int(model.max_seq_length), 2048)

    cur_bs = max(1, int(batch_size))
    while True:
        try:
            return model.encode(
                texts,
                batch_size=cur_bs,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
        except Exception as exc:
            msg = str(exc).lower()
            if "out of memory" in msg and cur_bs > 1:
                cur_bs = max(1, cur_bs // 2)
                if torch_mod.cuda.is_available():
                    torch_mod.cuda.empty_cache()
                print(f"[colab_gpu_job] CUDA OOM detected; retrying with batch_size={cur_bs}...")
                continue
            raise


def run_job(
    *,
    workspace: Path,
    task: str,
    model_name: str,
    batch_size: int,
) -> None:
    os.chdir(workspace)
    if str(workspace / "src") not in sys.path:
        sys.path.insert(0, str(workspace / "src"))

    chunks_path = workspace / "data" / "processed" / "chunks.jsonl"
    indexes_dir = workspace / "data" / "indexes"
    eval_dir = workspace / "data" / "eval"
    indexes_dir.mkdir(parents=True, exist_ok=True)
    eval_dir.mkdir(parents=True, exist_ok=True)

    if task in {"ingest", "all"}:
        from flight_baggage_agent.knowledge.ingestion.pipeline import IngestionPipeline

        pipeline = IngestionPipeline(workspace)
        summary, _ = pipeline.run(
            catalog_path=workspace / "data" / "raw" / "catalog.json",
            output_dir=workspace / "data" / "processed",
            ocr_mode="never",
        )
        print(f"[colab_gpu_job] Ingestion xong: {summary.chunk_count} chunks")

    if task in {"embed", "all"}:
        import numpy as np
        import torch
        from sentence_transformers import SentenceTransformer

        if not chunks_path.is_file():
            raise FileNotFoundError(f"Thiếu chunks.jsonl tại {chunks_path}")

        records = [
            json.loads(line)
            for line in chunks_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        chunk_ids = [r["chunk_id"] for r in records]
        texts = [r["text"] for r in records]

        device = "cuda" if torch.cuda.is_available() else "cpu"
        gpu_name = torch.cuda.get_device_name(0) if device == "cuda" else "cpu"
        print(f"[colab_gpu_job] Nạp model {model_name} trên device={device} ({gpu_name})...")

        t0 = time.perf_counter()
        model_kwargs = {"torch_dtype": torch.float16} if device == "cuda" else {}
        model = SentenceTransformer(model_name, device=device, model_kwargs=model_kwargs)
        vectors = _encode_with_oom_backoff(model, torch, texts, batch_size)
        vectors_fp16 = np.asarray(vectors, dtype=np.float16)

        npz_path = indexes_dir / "embeddings_v0.npz"
        np.savez_compressed(
            npz_path,
            chunk_ids=np.asarray(chunk_ids),
            vectors=vectors_fp16,
        )

        # Precompute query embeddings for offline zero-GPU evaluation if eval queries exist.
        queries_file = eval_dir / "retrieval_queries_v0.json"
        if queries_file.is_file():
            eval_payload = json.loads(queries_file.read_text(encoding="utf-8"))
            q_items = eval_payload.get("retrieval_queries", [])
            if q_items:
                q_ids = [q["query_id"] for q in q_items]
                q_vecs = _encode_with_oom_backoff(
                    model,
                    torch,
                    [q["query_text"] for q in q_items],
                    batch_size,
                )
                np.savez_compressed(
                    eval_dir / "query_embeddings_v0.npz",
                    query_ids=np.asarray(q_ids),
                    vectors=np.asarray(q_vecs, dtype=np.float16),
                )

        elapsed = round(time.perf_counter() - t0, 3)
        manifest = {
            "index_version": "0.1.0",
            "model_name": model_name,
            "dimension": int(vectors_fp16.shape[1]),
            "dtype": "float16",
            "num_chunks": len(chunk_ids),
            "chunks_sha256": _sha256_file(chunks_path),
            "compute_device": device,
            "gpu_name": gpu_name,
            "elapsed_seconds": elapsed,
        }
        (indexes_dir / "index_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"[colab_gpu_job] Đã tạo {npz_path.name} ({vectors_fp16.shape}) trong {elapsed}s")

    if task in {"eval", "all"}:
        eval_script = workspace / "scripts" / "data" / "run_eval.py"
        if eval_script.is_file():
            import subprocess

            subprocess.run([sys.executable, str(eval_script)], check=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Colab Pro GPU job runner")
    parser.add_argument("--workspace", default="/content/baggage_agent_job")
    parser.add_argument("--task", choices=["ingest", "embed", "eval", "all"], default="all")
    parser.add_argument("--model", default="BAAI/bge-m3")
    parser.add_argument("--batch-size", type=int, default=16)
    args = parser.parse_args(argv)
    run_job(
        workspace=Path(args.workspace),
        task=args.task,
        model_name=args.model,
        batch_size=args.batch_size,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
