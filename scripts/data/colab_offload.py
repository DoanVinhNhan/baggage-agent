"""Thin local controller to offload heavy ingestion/embedding/eval to Google Colab Pro GPU.

Uses ``google-colab-cli`` (``colab``) with two safeguards:
1. Strict file whitelist (never packs ``.env*``, ``*.credential``, ``*.identity-secret``,
   ``agent-*.json``, or ``secrets/``).
2. Automatic ``colab stop`` inside ``try...finally`` unless ``--keep-alive`` is passed,
   protecting Compute Units even on failure.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from flight_baggage_agent.knowledge.metadata.schema import SourceCatalog  # noqa: E402

FORBIDDEN_NAME_MARKERS: tuple[str, ...] = (
    ".env",
    ".credential",
    ".identity-secret",
    ".jwt",
    "secrets/",
)


def is_forbidden_path(rel_posix: str) -> bool:
    lower = rel_posix.lower()
    if any(marker in lower for marker in FORBIDDEN_NAME_MARKERS):
        return True
    name = Path(rel_posix).name.lower()
    if name.startswith("agent-") and name.endswith(".json"):
        return True
    return False


def collect_whitelist_files(repo_root: Path, *, task: str) -> list[Path]:
    """Collect only non-secret data & knowledge files needed for the Colab GPU job."""
    candidates: list[Path] = []
    fixed_files = [
        repo_root / "scripts" / "data" / "colab_gpu_job.py",
        repo_root / "scripts" / "data" / "run_eval.py",
        repo_root / "data" / "raw" / "catalog.json",
    ]
    for f in fixed_files:
        if f.is_file():
            candidates.append(f)

    # Knowledge package source files
    knowledge_dir = repo_root / "src" / "flight_baggage_agent"
    if knowledge_dir.is_dir():
        for py_file in sorted(knowledge_dir.rglob("*.py")):
            candidates.append(py_file)

    # Ontology & eval queries
    ontology_file = repo_root / "data" / "processed" / "ontology" / "ontology_v0.json"
    if ontology_file.is_file():
        candidates.append(ontology_file)
    eval_queries = repo_root / "data" / "eval" / "retrieval_queries_v0.json"
    if eval_queries.is_file():
        candidates.append(eval_queries)

    if task in {"embed", "eval", "all"}:
        chunks_file = repo_root / "data" / "processed" / "chunks.jsonl"
        if chunks_file.is_file():
            candidates.append(chunks_file)

    if task in {"ingest", "all"}:
        catalog_path = repo_root / "data" / "raw" / "catalog.json"
        if catalog_path.is_file():
            catalog = SourceCatalog.model_validate_json(catalog_path.read_text(encoding="utf-8"))
            for doc in catalog.documents:
                doc_file = repo_root / doc.file_path
                if doc_file.is_file():
                    candidates.append(doc_file)

    deduped: list[Path] = []
    seen: set[Path] = set()
    for path in candidates:
        rel = path.relative_to(repo_root).as_posix()
        if is_forbidden_path(rel):
            raise ValueError(f"Chặn file nhạy cảm khỏi gói upload Colab: {rel}")
        if path not in seen:
            seen.add(path)
            deduped.append(path)
    return deduped


def build_upload_bundle(repo_root: Path, bundle_path: Path, *, task: str) -> list[str]:
    files = collect_whitelist_files(repo_root, task=task)
    rel_paths: list[str] = []
    with tarfile.open(bundle_path, "w:gz") as tar:
        for f in files:
            rel = f.relative_to(repo_root).as_posix()
            tar.add(f, arcname=rel)
            rel_paths.append(rel)
    return rel_paths


CommandRunner = Callable[[list[str]], subprocess.CompletedProcess[str]]


def _default_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, text=True, capture_output=False, check=True)


def run_colab_offload(
    *,
    repo_root: Path,
    task: str = "all",
    gpu: str = "L4",
    session_name: str = "huy-baggage-gpu",
    model_name: str = "BAAI/bge-m3",
    keep_alive: bool = False,
    dry_run: bool = False,
    runner: CommandRunner = _default_runner,
) -> list[list[str]]:
    """Orchestrate Colab Pro VM lifecycle with guaranteed cleanup in ``finally``."""
    executed: list[list[str]] = []

    def _run(cmd: list[str]) -> None:
        executed.append(cmd)
        if not dry_run:
            runner(cmd)

    remote_ws = "/content/baggage_agent_job"
    remote_bundle = "/content/baggage_bundle.tar.gz"
    session_created = False

    with tempfile.TemporaryDirectory() as tmp_dir:
        bundle_path = Path(tmp_dir) / "baggage_bundle.tar.gz"
        bundled_files = build_upload_bundle(repo_root, bundle_path, task=task)
        print(f"[colab_offload] Đóng gói {len(bundled_files)} file an toàn (task={task}).")

        try:
            # Provision GPU VM (fallback L4 -> T4 if L4 quota is unavailable).
            try:
                _run(["colab", "new", "-s", session_name, "--gpu", gpu])
                session_created = True
            except subprocess.CalledProcessError:
                if gpu.upper() != "T4":
                    print(f"[colab_offload] GPU {gpu} không khả dụng, fallback sang T4...")
                    _run(["colab", "new", "-s", session_name, "--gpu", "T4"])
                    session_created = True
                else:
                    raise

            _run(["colab", "upload", "-s", session_name, str(bundle_path), remote_bundle])

            # Install heavy ML packages ONLY inside the Colab VM, never on Huy's PC.
            _run(
                [
                    "colab",
                    "install",
                    "-s",
                    session_name,
                    "sentence-transformers",
                    "pymupdf",
                    "pdfplumber",
                    "beautifulsoup4",
                    "html2text",
                    "pydantic",
                ]
            )

            unpack_and_run_py = (
                "import pathlib, subprocess, sys, tarfile\n"
                f"ws = pathlib.Path({remote_ws!r})\n"
                "ws.mkdir(parents=True, exist_ok=True)\n"
                f"with tarfile.open({remote_bundle!r}, 'r:gz') as tf:\n"
                "    tf.extractall(ws)\n"
                "res = subprocess.run([\n"
                "    sys.executable,\n"
                "    str(ws / 'scripts' / 'data' / 'colab_gpu_job.py'),\n"
                "    '--workspace', str(ws),\n"
                f"    '--task', {task!r},\n"
                f"    '--model', {model_name!r},\n"
                "], text=True, capture_output=True, check=False)\n"
                "if res.stdout:\n"
                "    print(res.stdout)\n"
                "if res.stderr:\n"
                "    print(res.stderr, file=sys.stderr)\n"
                "if res.returncode != 0:\n"
                "    raise subprocess.CalledProcessError(res.returncode, res.args)\n"
            )
            exec_script = Path(tmp_dir) / "remote_entry.py"
            exec_script.write_text(unpack_and_run_py, encoding="utf-8")
            _run(["colab", "exec", "-s", session_name, "--timeout", "300", "-f", str(exec_script)])

            # Download lightweight artifacts back to local repo.
            downloads = [
                (f"{remote_ws}/data/indexes/embeddings_v0.npz", repo_root / "data/indexes/embeddings_v0.npz"),
                (f"{remote_ws}/data/indexes/index_manifest.json", repo_root / "data/indexes/index_manifest.json"),
                (f"{remote_ws}/data/eval/query_embeddings_v0.npz", repo_root / "data/eval/query_embeddings_v0.npz"),
                (f"{remote_ws}/data/eval/eval_report_v0.json", repo_root / "data/eval/eval_report_v0.json"),
            ]
            if task in {"ingest", "all"}:
                downloads.extend(
                    [
                        (f"{remote_ws}/data/processed/pages.jsonl", repo_root / "data/processed/pages.jsonl"),
                        (f"{remote_ws}/data/processed/chunks.jsonl", repo_root / "data/processed/chunks.jsonl"),
                        (
                            f"{remote_ws}/data/processed/pipeline_manifest.json",
                            repo_root / "data/processed/pipeline_manifest.json",
                        ),
                    ]
                )

            for remote_file, local_file in downloads:
                local_file.parent.mkdir(parents=True, exist_ok=True)
                try:
                    _run(["colab", "download", "-s", session_name, remote_file, str(local_file)])
                except subprocess.CalledProcessError:
                    # Optional outputs (e.g. eval when running embed-only) may not exist.
                    pass
        finally:
            if session_created and not keep_alive:
                try:
                    _run(["colab", "stop", "-s", session_name])
                except Exception as exc:
                    print(f"[colab_offload] Cảnh báo khi dừng session {session_name}: {exc}", file=sys.stderr)

    return executed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Đẩy tác vụ nặng (PDF ingest, BAAI/bge-m3 GPU embedding, eval) lên Google Colab Pro"
    )
    parser.add_argument("--task", choices=["ingest", "embed", "eval", "all"], default="all")
    parser.add_argument("--gpu", default="L4", help="GPU mục tiêu (L4, T4, A100...)")
    parser.add_argument("--session", default="huy-baggage-gpu")
    parser.add_argument("--model", default="BAAI/bge-m3")
    parser.add_argument("--keep-alive", action="store_true", help="Giữ ấm kernel Colab sau khi chạy")
    parser.add_argument("--stop", action="store_true", help="Chỉ dừng session Colab đang mở")
    parser.add_argument("--dry-run", action="store_true", help="Đóng gói và in kế hoạch lệnh, không tạo VM")
    args = parser.parse_args(argv)

    if not args.dry_run and shutil.which("colab") is None:
        print("Không tìm thấy lệnh 'colab'. Cài bằng: pip install google-colab-cli", file=sys.stderr)
        return 1

    if args.stop:
        subprocess.run(["colab", "stop", "-s", args.session], check=False)
        return 0

    cmds = run_colab_offload(
        repo_root=REPO_ROOT,
        task=args.task,
        gpu=args.gpu,
        session_name=args.session,
        model_name=args.model,
        keep_alive=args.keep_alive,
        dry_run=args.dry_run,
    )
    if args.dry_run:
        print("[colab_offload] Dry-run commands:")
        for c in cmds:
            print(" ", " ".join(c))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
