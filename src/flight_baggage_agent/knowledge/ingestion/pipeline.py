"""End-to-end deterministic ingestion pipeline: raw -> pages -> chunks -> validated JSONL."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from flight_baggage_agent.knowledge.ingestion.chunker import (
    PIPELINE_VERSION,
    HeadingTableChunker,
)
from flight_baggage_agent.knowledge.ingestion.opencode_ocr import OpenCodeVisionOCR
from flight_baggage_agent.knowledge.ingestion.pdf_extractor import (
    DocumentExtractor,
    OCRMode,
)
from flight_baggage_agent.knowledge.metadata.schema import (
    DocumentChunk,
    SourceCatalog,
)
from flight_baggage_agent.knowledge.metadata.validator import (
    MetadataValidator,
    ValidationReport,
)


@dataclass(frozen=True)
class IngestionSummary:
    pipeline_version: str
    document_count: int
    page_count: int
    chunk_count: int
    ocr_page_count: int
    chunks_sha256: str
    valid_locator_rate: float
    validation_errors: int
    validation_warnings: int


class IngestionPipeline:
    """Runs repeatable extraction, chunking, and quality validation."""

    def __init__(
        self,
        repo_root: Path,
        *,
        extractor: DocumentExtractor | None = None,
        chunker: HeadingTableChunker | None = None,
    ) -> None:
        self.repo_root = repo_root
        self.extractor = extractor or DocumentExtractor()
        self.chunker = chunker or HeadingTableChunker()

    @classmethod
    def with_opencode_ocr(
        cls,
        repo_root: Path,
        *,
        cache_dir: Path,
        models: list[str] | None = None,
    ) -> IngestionPipeline:
        ocr = OpenCodeVisionOCR(cache_dir=cache_dir, models=models)
        return cls(repo_root, extractor=DocumentExtractor(ocr_client=ocr))

    def run(
        self,
        *,
        catalog_path: Path,
        output_dir: Path,
        ocr_mode: OCRMode = "auto",
    ) -> tuple[IngestionSummary, ValidationReport]:
        catalog = SourceCatalog.model_validate_json(catalog_path.read_text(encoding="utf-8"))
        validator = MetadataValidator(self.repo_root)
        catalog_issues = validator.validate_catalog(catalog, verify_files_on_disk=True)
        catalog_errors = [i for i in catalog_issues if i.severity.value == "error"]
        if catalog_errors:
            msgs = "; ".join(e.message for e in catalog_errors)
            raise ValueError(f"Catalog raw validation failed before ingestion: {msgs}")

        output_dir.mkdir(parents=True, exist_ok=True)
        pages_path = output_dir / "pages.jsonl"
        chunks_path = output_dir / "chunks.jsonl"
        manifest_path = output_dir / "pipeline_manifest.json"

        all_pages = []
        all_chunks: list[DocumentChunk] = []
        per_doc_stats: list[dict[str, object]] = []

        for doc in catalog.documents:
            pages = self.extractor.extract_document(doc, self.repo_root, ocr_mode=ocr_mode)
            chunks = self.chunker.chunk_document(doc, pages)
            all_pages.extend(pages)
            all_chunks.extend(chunks)
            per_doc_stats.append(
                {
                    "source_id": doc.source_id,
                    "pages": len(pages),
                    "chunks": len(chunks),
                    "ocr_pages": sum(
                        1 for p in pages if p.extraction_method.value == "opencode_vlm_ocr"
                    ),
                }
            )

        report = validator.validate_all(catalog, all_chunks, verify_files_on_disk=True)
        if not report.is_valid:
            errs = "; ".join(e.message for e in report.errors)
            raise ValueError(f"Processed chunk validation failed: {errs}")

        pages_lines = [
            json.dumps(
                {
                    "source_id": p.source_id,
                    "page_number": p.page_number,
                    "text": p.text,
                    "detected_headings": p.detected_headings,
                    "extraction_method": p.extraction_method.value,
                    "compute_backend": p.compute_backend.value,
                    "ocr_model": p.ocr_model,
                    "routing_reason": p.routing_reason,
                },
                ensure_ascii=False,
            )
            for p in all_pages
        ]
        pages_path.write_text("\n".join(pages_lines) + "\n", encoding="utf-8")

        chunk_lines = [
            json.dumps(chunk.model_dump(mode="json"), ensure_ascii=False)
            for chunk in all_chunks
        ]
        chunks_payload = "\n".join(chunk_lines) + "\n"
        chunks_path.write_text(chunks_payload, encoding="utf-8")
        chunks_sha256 = hashlib.sha256(chunks_payload.encode("utf-8")).hexdigest()

        ocr_page_count = sum(
            1 for p in all_pages if p.extraction_method.value == "opencode_vlm_ocr"
        )
        summary = IngestionSummary(
            pipeline_version=PIPELINE_VERSION,
            document_count=len(catalog.documents),
            page_count=len(all_pages),
            chunk_count=len(all_chunks),
            ocr_page_count=ocr_page_count,
            chunks_sha256=chunks_sha256,
            valid_locator_rate=report.valid_locator_rate,
            validation_errors=len(report.errors),
            validation_warnings=len(report.warnings),
        )

        manifest = {
            **asdict(summary),
            "ocr_mode": ocr_mode,
            "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "documents": per_doc_stats,
        }
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return summary, report
