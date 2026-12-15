"""Verify data/raw/catalog.json against disk SHA-256 checksums and human-doc/pdf-checksums.sha256."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from flight_baggage_agent.knowledge.metadata.schema import DocumentChunk, SourceCatalog  # noqa: E402
from flight_baggage_agent.knowledge.metadata.validator import MetadataValidator  # noqa: E402


def load_reference_checksums(checksum_file: Path) -> dict[str, str]:
    """Return mapping of filename -> expected sha256 from pdf-checksums.sha256."""
    mapping: dict[str, str] = {}
    for raw_line in checksum_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) >= 2:
            mapping[parts[-1]] = parts[0].lower()
    return mapping


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kiểm định tính toàn vẹn của data/raw/catalog.json")
    parser.add_argument("--catalog", default=str(REPO_ROOT / "data" / "raw" / "catalog.json"))
    parser.add_argument("--chunks", default=str(REPO_ROOT / "data" / "processed" / "chunks.jsonl"))
    parser.add_argument("--checksums", default=str(REPO_ROOT / "human-doc" / "pdf-checksums.sha256"))
    args = parser.parse_args(argv)

    catalog_path = Path(args.catalog)
    catalog = SourceCatalog.model_validate_json(catalog_path.read_text(encoding="utf-8"))

    chunks: list[DocumentChunk] = []
    chunks_path = Path(args.chunks)
    if chunks_path.is_file():
        for line in chunks_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                chunks.append(DocumentChunk.model_validate(json.loads(line)))

    validator = MetadataValidator(REPO_ROOT)
    report = validator.validate_all(catalog, chunks, verify_files_on_disk=True)

    checksum_path = Path(args.checksums)
    checksum_errors: list[str] = []
    if checksum_path.is_file():
        expected_map = load_reference_checksums(checksum_path)
        catalog_by_filename = {Path(d.file_path).name: d.sha256 for d in catalog.documents}
        for fname, exp_sha in expected_map.items():
            got_sha = catalog_by_filename.get(fname)
            if got_sha != exp_sha:
                checksum_errors.append(
                    f"Lệch checksum so với pdf-checksums.sha256 cho '{fname}': catalog={got_sha}, ref={exp_sha}"
                )

    print(
        f"Đã kiểm tra {report.checked_documents} tài liệu, {report.checked_chunks} chunks | "
        f"valid_locator_rate={report.valid_locator_rate:.1%} | "
        f"errors={len(report.errors) + len(checksum_errors)} | warnings={len(report.warnings)}"
    )
    for warn in report.warnings:
        print(f"  [WARN] ({warn.code}) {warn.message}")
    for err in report.errors:
        print(f"  [ERROR] ({err.code}) {err.message}", file=sys.stderr)
    for cerr in checksum_errors:
        print(f"  [ERROR] (reference_checksum_mismatch) {cerr}", file=sys.stderr)

    return 0 if (report.is_valid and not checksum_errors) else 1


if __name__ == "__main__":
    raise SystemExit(main())
