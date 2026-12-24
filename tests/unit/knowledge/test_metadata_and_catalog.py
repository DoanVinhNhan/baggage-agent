"""Unit tests for Stage 1: Metadata schema, validator, catalog inventory, and source registration."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from flight_baggage_agent.knowledge.metadata.schema import (
    ApplicabilityScope,
    AuthorityTier,
    BaggageScope,
    ChunkLocator,
    DocCategory,
    DocumentChunk,
    EffectiveStatus,
    SourceCatalog,
    SourceDocumentMetadata,
    UsageRights,
    VerificationStatus,
)
from flight_baggage_agent.knowledge.metadata.validator import MetadataValidator, compute_file_sha256

REPO_ROOT = Path(__file__).resolve().parents[3]


def _make_sample_doc(
    source_id: str = "sample-doc-01",
    sha256: str = "a" * 64,
    file_path: str = "data/raw/sample.pdf",
    effective_status: EffectiveStatus = EffectiveStatus.ACTIVE,
    superseded_by: str | None = None,
    effective_from: date | None = date(2026, 1, 1),
    effective_to: date | None = None,
) -> SourceDocumentMetadata:
    return SourceDocumentMetadata(
        source_id=source_id,
        title="Tài liệu mẫu kiểm thử",
        publisher="Cục HKVN",
        doc_category=DocCategory.NATIONAL_LAW_SECURITY,
        authority_tier=AuthorityTier.MANDATORY_REGULATION,
        scope=ApplicabilityScope(countries=["VN"], baggage_scope=BaggageScope.CABIN),
        collected_date=date(2026, 12, 15),
        effective_from=effective_from,
        effective_to=effective_to,
        effective_status=effective_status,
        superseded_by=superseded_by,
        version="1.0",
        language="vi",
        file_path=file_path,
        official_url="https://caa.gov.vn/sample.pdf",
        sha256=sha256,
        page_count=10,
        usage_rights=UsageRights.PUBLIC,
        verification_status=VerificationStatus.VERIFIED,
    )


def test_real_catalog_matches_public_files_and_excludes_internal_documents() -> None:
    catalog_path = REPO_ROOT / "data" / "raw" / "catalog.json"
    catalog = SourceCatalog.model_validate_json(catalog_path.read_text(encoding="utf-8"))
    assert len(catalog.documents) >= 5

    validator = MetadataValidator(REPO_ROOT, reference_date=date(2026, 12, 15))
    report = validator.validate_all(catalog, verify_files_on_disk=True)
    assert report.is_valid, f"Catalog có lỗi: {report.errors}"

    for doc in catalog.documents:
        assert doc.file_path.startswith("data/raw/")
        assert doc.authority_tier != AuthorityTier.INTERNAL_TECHNICAL
        assert doc.doc_category not in {DocCategory.TECHNICAL_INTEGRATION, DocCategory.PROJECT_SPECIFICATION}
        assert doc.usage_rights != UsageRights.INTERNAL_NON_SECRET


def test_superseded_document_warning():
    old = _make_sample_doc(source_id="old-policy", effective_status=EffectiveStatus.SUPERSEDED,
                           superseded_by="new-policy")
    current = _make_sample_doc(source_id="new-policy", sha256="b" * 64, file_path="data/raw/new.pdf")
    catalog = SourceCatalog(catalog_version="0.1.0", updated_at=date(2026, 12, 15), documents=[old, current])
    report = MetadataValidator(REPO_ROOT).validate_all(catalog, verify_files_on_disk=False)
    assert ("old-policy", "document_superseded") in {(w.source_id, w.code) for w in report.warnings}


def test_schema_rejects_invalid_dates_and_missing_superseded_by() -> None:
    with pytest.raises(ValueError, match="effective_to"):
        _make_sample_doc(
            effective_from=date(2026, 12, 10),
            effective_to=date(2026, 11, 1),
        )

    with pytest.raises(ValueError, match="superseded_by"):
        _make_sample_doc(
            effective_status=EffectiveStatus.SUPERSEDED,
            superseded_by=None,
        )


def test_chunk_locator_formatting_and_contract_v0_source_mapping() -> None:
    doc = _make_sample_doc()
    locator = ChunkLocator(
        page_start=7,
        page_end=8,
        section_path=["3 Đầu vào người dùng", "3.3 Gợi ý danh mục"],
        table_index=1,
    )
    assert locator.format_locator() == "Trang 7-8, Mục 3 Đầu vào người dùng > 3.3 Gợi ý danh mục, Bảng 1"

    chunk = DocumentChunk(
        chunk_id="chk-001",
        source_id=doc.source_id,
        pipeline_version="0.1.0",
        chunk_index=0,
        text="Nội dung quy định mẫu",
        char_count=len("Nội dung quy định mẫu"),
        locator=locator,
        baggage_scope=BaggageScope.CABIN,
        doc_category=doc.doc_category,
        authority_tier=doc.authority_tier,
    )
    contract_source = chunk.to_contract_source(doc)
    assert contract_source == {
        "source_id": "sample-doc-01",
        "title": "Tài liệu mẫu kiểm thử",
        "publisher": "Cục HKVN",
        "version": "1.0",
        "effective_date": "2026-01-01",
        "url": "https://caa.gov.vn/sample.pdf",
        "locator": "Trang 7-8, Mục 3 Đầu vào người dùng > 3.3 Gợi ý danh mục, Bảng 1",
    }


def test_validator_catches_duplicates_and_orphan_or_out_of_bounds_chunks() -> None:
    doc1 = _make_sample_doc(source_id="doc-one", sha256="b" * 64)
    doc2 = _make_sample_doc(source_id="doc-two", sha256="b" * 64)  # same sha256!
    catalog = SourceCatalog(
        catalog_version="0.1.0",
        updated_at=date(2026, 12, 15),
        documents=[doc1, doc2],
    )
    bad_chunks = [
        DocumentChunk(
            chunk_id="chk-orphan",
            source_id="non-existent-doc",
            pipeline_version="0.1.0",
            chunk_index=0,
            text="Mồ côi",
            char_count=len("Mồ côi"),
            locator=ChunkLocator(page_start=1, page_end=1, section_title="Mục 1"),
            baggage_scope=BaggageScope.CABIN,
            doc_category=DocCategory.NATIONAL_LAW_SECURITY,
            authority_tier=AuthorityTier.MANDATORY_REGULATION,
        ),
        DocumentChunk(
            chunk_id="chk-oob",
            source_id="doc-one",
            pipeline_version="0.1.0",
            chunk_index=1,
            text="Vượt trang",
            char_count=len("Vượt trang"),
            locator=ChunkLocator(page_start=12, page_end=12, section_title="Mục 9"),
            baggage_scope=BaggageScope.CABIN,
            doc_category=DocCategory.NATIONAL_LAW_SECURITY,
            authority_tier=AuthorityTier.MANDATORY_REGULATION,
        ),
    ]
    validator = MetadataValidator(REPO_ROOT)
    report = validator.validate_all(catalog, bad_chunks, verify_files_on_disk=False)
    error_codes = {e.code for e in report.errors}
    assert "duplicate_sha256" in error_codes
    assert "orphan_chunk" in error_codes
    assert "locator_page_out_of_bounds" in error_codes


def test_register_file_into_catalog_roundtrip(tmp_path: Path) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "acquire_source", REPO_ROOT / "scripts" / "data" / "acquire_source.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    catalog_file = tmp_path / "data" / "raw" / "catalog.json"
    catalog_file.parent.mkdir(parents=True, exist_ok=True)
    catalog_file.write_text(
        '{"catalog_version": "0.1.0", "updated_at": "2026-12-15", "documents": []}',
        encoding="utf-8",
    )

    sample_html = tmp_path / "vna_policy.html"
    sample_html.write_text("<html><body><h1>Hành lý xách tay 12kg</h1></body></html>", encoding="utf-8")

    registered = mod.register_file_into_catalog(
        source_file=sample_html,
        source_id="vna-carry-on-test",
        title="Quy định hành lý xách tay VNA",
        publisher="Vietnam Airlines",
        doc_category=DocCategory.AIRLINE_POLICY,
        authority_tier=AuthorityTier.OPERATING_CARRIER,
        baggage_scope=BaggageScope.CABIN,
        carriers=["VN"],
        official_url="https://www.vietnamairlines.com/vn/vi/travel-information/baggage",
        target_subdir="data/raw/airlines/vna",
        catalog_path=catalog_file,
        repo_root=tmp_path,
    )
    assert registered.sha256 == compute_file_sha256(sample_html)
    assert (tmp_path / registered.file_path).is_file()

    # Duplicate registration must be rejected
    with pytest.raises(ValueError, match="SHA-256"):
        mod.register_file_into_catalog(
            source_file=sample_html,
            source_id="vna-carry-on-duplicate",
            title="Bản trùng",
            publisher="Vietnam Airlines",
            doc_category=DocCategory.AIRLINE_POLICY,
            authority_tier=AuthorityTier.OPERATING_CARRIER,
            catalog_path=catalog_file,
            repo_root=tmp_path,
        )
