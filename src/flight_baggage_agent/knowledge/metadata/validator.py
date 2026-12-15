"""Automated data quality validator for catalog metadata, raw files, and chunks."""

from __future__ import annotations

import hashlib
from datetime import date
from enum import Enum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from flight_baggage_agent.knowledge.metadata.schema import (
    DocumentChunk,
    EffectiveStatus,
    SourceCatalog,
    SourceDocumentMetadata,
)


class ValidationSeverity(str, Enum):
    ERROR = "error"
    WARNING = "warning"


class ValidationIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    severity: ValidationSeverity
    code: str
    message: str
    source_id: str | None = None
    chunk_id: str | None = None


class ValidationReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    checked_documents: int = 0
    checked_chunks: int = 0
    valid_locator_chunks: int = 0
    issues: list[ValidationIssue] = Field(default_factory=list)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == ValidationSeverity.ERROR]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == ValidationSeverity.WARNING]

    @property
    def is_valid(self) -> bool:
        return len(self.errors) == 0

    @property
    def valid_locator_rate(self) -> float:
        if self.checked_chunks == 0:
            return 1.0
        return self.valid_locator_chunks / self.checked_chunks


def compute_file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


class MetadataValidator:
    """Checks catalog completeness, duplicate SHA-256/IDs, raw immutability, and chunk locators."""

    def __init__(self, repo_root: Path, *, reference_date: date | None = None) -> None:
        self.repo_root = repo_root
        self.reference_date = reference_date or date.today()

    def validate_catalog(
        self,
        catalog: SourceCatalog,
        *,
        verify_files_on_disk: bool = True,
    ) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        seen_ids: dict[str, SourceDocumentMetadata] = {}
        seen_hashes: dict[str, str] = {}

        for doc in catalog.documents:
            if doc.source_id in seen_ids:
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        code="duplicate_source_id",
                        message=f"Trùng source_id '{doc.source_id}' trong catalog.",
                        source_id=doc.source_id,
                    )
                )
            else:
                seen_ids[doc.source_id] = doc

            if doc.sha256 in seen_hashes and seen_hashes[doc.sha256] != doc.source_id:
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        code="duplicate_sha256",
                        message=(
                            f"Tài liệu '{doc.source_id}' có cùng mã SHA-256 với "
                            f"'{seen_hashes[doc.sha256]}' (tài liệu trùng)."
                        ),
                        source_id=doc.source_id,
                    )
                )
            else:
                seen_hashes[doc.sha256] = doc.source_id

            if doc.effective_status == EffectiveStatus.EXPIRED or (
                doc.effective_to is not None and doc.effective_to < self.reference_date
            ):
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.WARNING,
                        code="document_expired",
                        message=f"Tài liệu '{doc.source_id}' đã hết hiệu lực.",
                        source_id=doc.source_id,
                    )
                )

            if doc.effective_status == EffectiveStatus.SUPERSEDED:
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.WARNING,
                        code="document_superseded",
                        message=(
                            f"Tài liệu '{doc.source_id}' đã bị thay thế bởi "
                            f"'{doc.superseded_by}'."
                        ),
                        source_id=doc.source_id,
                    )
                )

            if doc.effective_status == EffectiveStatus.PARTIALLY_REPEALED:
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.WARNING,
                        code="document_partially_repealed",
                        message=(
                            f"Tài liệu '{doc.source_id}' đã hết hiệu lực một phần; "
                            "cần đối chiếu văn bản sửa đổi/bãi bỏ liên quan."
                        ),
                        source_id=doc.source_id,
                    )
                )

            if doc.is_stale(self.reference_date):
                anchor = doc.last_verified_at or doc.collected_date
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.WARNING,
                        code="source_stale",
                        message=(
                            f"Tài liệu '{doc.source_id}' đã quá hạn rà soát "
                            f"(kiểm chứng gần nhất: {anchor.isoformat()}, "
                            f"chu kỳ: {doc.review_interval_days} ngày)."
                        ),
                        source_id=doc.source_id,
                    )
                )

            if verify_files_on_disk:
                raw_path = self.repo_root / doc.file_path
                if not raw_path.is_file():
                    issues.append(
                        ValidationIssue(
                            severity=ValidationSeverity.ERROR,
                            code="missing_raw_file",
                            message=f"Không tìm thấy file gốc '{doc.file_path}'.",
                            source_id=doc.source_id,
                        )
                    )
                else:
                    actual_hash = compute_file_sha256(raw_path)
                    if actual_hash != doc.sha256:
                        issues.append(
                            ValidationIssue(
                                severity=ValidationSeverity.ERROR,
                                code="sha256_mismatch",
                                message=(
                                    f"Checksum file gốc '{doc.file_path}' bị lệch "
                                    f"(expected {doc.sha256[:12]}..., got {actual_hash[:12]}...)."
                                ),
                                source_id=doc.source_id,
                            )
                        )

        seen_doc_numbers = {
            doc.document_number.strip().upper(): doc
            for doc in catalog.documents
            if doc.document_number and doc.document_number.strip()
        }

        # Cross-document reference checks (superseded_by, original_source_id, and repeals)
        for doc in catalog.documents:
            if doc.superseded_by and doc.superseded_by not in seen_ids:
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        code="missing_superseded_by_target",
                        message=(
                            f"Tài liệu '{doc.source_id}' trỏ superseded_by tới "
                            f"'{doc.superseded_by}' chưa có trong catalog."
                        ),
                        source_id=doc.source_id,
                    )
                )
            if doc.original_source_id and doc.original_source_id not in seen_ids:
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        code="missing_original_source",
                        message=(
                            f"Bản dịch '{doc.source_id}' thiếu liên kết bản gốc "
                            f"'{doc.original_source_id}' trong catalog."
                        ),
                        source_id=doc.source_id,
                    )
                )
            if doc.effective_status in {
                EffectiveStatus.ACTIVE,
                EffectiveStatus.ISSUED_NOT_EFFECTIVE,
                EffectiveStatus.PARTIALLY_REPEALED,
            }:
                for repeal_ref in doc.repeals:
                    key = repeal_ref.strip()
                    target_doc = seen_ids.get(key) or seen_doc_numbers.get(key.upper())
                    if target_doc is not None and target_doc.effective_status == EffectiveStatus.ACTIVE:
                        issues.append(
                            ValidationIssue(
                                severity=ValidationSeverity.ERROR,
                                code="repealed_target_still_active",
                                message=(
                                    f"Tài liệu '{doc.source_id}' ghi repeals '{repeal_ref}', "
                                    f"nhưng '{target_doc.source_id}' vẫn đang có effective_status='active'."
                                ),
                                source_id=target_doc.source_id,
                            )
                        )

        return issues

    def validate_chunks(
        self,
        catalog: SourceCatalog,
        chunks: list[DocumentChunk],
    ) -> tuple[list[ValidationIssue], int]:
        issues: list[ValidationIssue] = []
        docs_by_id = catalog.by_id()
        seen_chunk_ids: set[str] = set()
        valid_locators = 0

        for chunk in chunks:
            if chunk.chunk_id in seen_chunk_ids:
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        code="duplicate_chunk_id",
                        message=f"Trùng chunk_id '{chunk.chunk_id}'.",
                        source_id=chunk.source_id,
                        chunk_id=chunk.chunk_id,
                    )
                )
            seen_chunk_ids.add(chunk.chunk_id)

            parent = docs_by_id.get(chunk.source_id)
            if parent is None:
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        code="orphan_chunk",
                        message=(
                            f"Chunk '{chunk.chunk_id}' mất liên kết nguồn: "
                            f"source_id '{chunk.source_id}' không tồn tại trong catalog."
                        ),
                        source_id=chunk.source_id,
                        chunk_id=chunk.chunk_id,
                    )
                )
                continue

            locator_ok = True
            if parent.page_count is not None and chunk.locator.page_end > parent.page_count:
                locator_ok = False
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        code="locator_page_out_of_bounds",
                        message=(
                            f"Chunk '{chunk.chunk_id}' trỏ tới trang {chunk.locator.page_end} "
                            f"vượt quá tổng số trang ({parent.page_count}) của '{parent.source_id}'."
                        ),
                        source_id=chunk.source_id,
                        chunk_id=chunk.chunk_id,
                    )
                )

            if not chunk.locator.section_path and not chunk.locator.section_title:
                locator_ok = False
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.WARNING,
                        code="locator_missing_section",
                        message=f"Chunk '{chunk.chunk_id}' thiếu thông tin mục/tiêu đề (section).",
                        source_id=chunk.source_id,
                        chunk_id=chunk.chunk_id,
                    )
                )

            if not chunk.text.strip() or chunk.char_count != len(chunk.text):
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        code="invalid_chunk_text",
                        message=f"Chunk '{chunk.chunk_id}' rỗng hoặc sai char_count.",
                        source_id=chunk.source_id,
                        chunk_id=chunk.chunk_id,
                    )
                )

            if locator_ok:
                valid_locators += 1

        return issues, valid_locators

    def validate_all(
        self,
        catalog: SourceCatalog,
        chunks: list[DocumentChunk] | None = None,
        *,
        verify_files_on_disk: bool = True,
    ) -> ValidationReport:
        issues = self.validate_catalog(catalog, verify_files_on_disk=verify_files_on_disk)
        chunk_list = chunks or []
        chunk_issues, valid_locators = self.validate_chunks(catalog, chunk_list)
        issues.extend(chunk_issues)
        return ValidationReport(
            checked_documents=len(catalog.documents),
            checked_chunks=len(chunk_list),
            valid_locator_chunks=valid_locators,
            issues=issues,
        )
