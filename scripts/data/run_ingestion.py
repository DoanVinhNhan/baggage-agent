"""CLI entrypoint to run the deterministic ingestion pipeline locally or inside Colab."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from flight_baggage_agent.knowledge.ingestion.opencode_ocr import (  # noqa: E402
    OpenCodeVisionOCR,
    resolve_live_free_vision_models,
)
from flight_baggage_agent.knowledge.ingestion.pdf_extractor import DocumentExtractor  # noqa: E402
from flight_baggage_agent.knowledge.ingestion.pipeline import IngestionPipeline  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chạy pipeline bóc tách PDF/HTML -> chunks.jsonl")
    parser.add_argument("--catalog", default=str(REPO_ROOT / "data" / "raw" / "catalog.json"))
    parser.add_argument("--output-dir", default=str(REPO_ROOT / "data" / "processed"))
    parser.add_argument("--ocr-mode", choices=["auto", "never", "always"], default="auto")
    parser.add_argument("--opencode-model", default=None, help="Chỉ định model OpenCode VLM cụ thể")
    args = parser.parse_args(argv)

    output_dir = Path(args.output_dir)
    cache_dir = output_dir / "ocr_cache"
    ocr_client = None
    if args.ocr_mode != "never":
        models = (
            [args.opencode_model]
            if args.opencode_model
            else resolve_live_free_vision_models(cache_dir=cache_dir)
        )
        ocr_client = OpenCodeVisionOCR(cache_dir=cache_dir, models=models, max_concurrency=2)

    pipeline = IngestionPipeline(
        REPO_ROOT,
        extractor=DocumentExtractor(ocr_client=ocr_client),
    )
    summary, report = pipeline.run(
        catalog_path=Path(args.catalog),
        output_dir=output_dir,
        ocr_mode=args.ocr_mode,
    )

    print(
        f"Ingestion hoàn tất (v{summary.pipeline_version}): "
        f"{summary.document_count} tài liệu, {summary.page_count} trang, "
        f"{summary.chunk_count} chunks (OCR: {summary.ocr_page_count} trang) | "
        f"valid_locator_rate={summary.valid_locator_rate:.1%} | "
        f"chunks_sha256={summary.chunks_sha256[:12]}..."
    )
    for w in report.warnings:
        print(f"  [WARN] ({w.code}) {w.message}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
