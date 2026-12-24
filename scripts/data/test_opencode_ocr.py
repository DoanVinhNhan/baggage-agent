"""Smoke-test OpenCode Free Vision OCR on a single page of a public PDF."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

import fitz

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from flight_baggage_agent.knowledge.ingestion.opencode_ocr import (  # noqa: E402
    OpenCodeVisionOCR,
    PrivacyGuard,
    resolve_live_free_vision_models,
)
from flight_baggage_agent.knowledge.metadata.schema import SourceCatalog  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kiểm thử nhanh OpenCode Free Vision OCR trên 1 trang PDF")
    parser.add_argument("--pdf")
    parser.add_argument("--page", type=int, default=7, help="Số trang (1-indexed)")
    parser.add_argument("--source-id", default="vn-bca-tt-14-2026-avsec")
    parser.add_argument("--model", default=None)
    args = parser.parse_args(argv)

    catalog = SourceCatalog.model_validate_json(
        (REPO_ROOT / "data" / "raw" / "catalog.json").read_text(encoding="utf-8")
    )
    doc = catalog.by_id()[args.source_id]
    PrivacyGuard.ensure_allowed(doc)

    pdf_path = REPO_ROOT / doc.file_path
    if args.pdf and (REPO_ROOT / args.pdf).resolve() != pdf_path.resolve():
        parser.error("Đường dẫn PDF phải khớp với tài liệu trong danh mục hành lý.")
    with fitz.open(pdf_path) as fitz_doc:
        if args.page < 1 or args.page > len(fitz_doc):
            raise ValueError(f"Trang {args.page} nằm ngoài phạm vi 1..{len(fitz_doc)}")
        png_bytes = fitz_doc[args.page - 1].get_pixmap(dpi=200).tobytes("png")

    cache_dir = REPO_ROOT / "data" / "processed" / "ocr_cache"
    models = [args.model] if args.model else resolve_live_free_vision_models(cache_dir=cache_dir)
    client = OpenCodeVisionOCR(cache_dir=cache_dir, models=models)
    result = asyncio.run(client.ocr_image(png_bytes, doc=doc))
    print(f"Model={result.model} | cache_hit={result.cache_hit} | key={result.cache_key[:12]}...")
    print("=" * 60)
    print(result.markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
