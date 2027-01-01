"""Unit tests for Regulatory Freshness, Temporal Retrieval, Legal Chunking, Supersede CLI & Incremental Embeddings."""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import httpx
import numpy as np
import pytest

from flight_baggage_agent.knowledge.ingestion.chunker import HeadingTableChunker
from flight_baggage_agent.knowledge.ingestion.pdf_extractor import ExtractedPage, detect_headings
from flight_baggage_agent.knowledge.metadata.schema import (
    ApplicabilityScope,
    AuthorityTier,
    BaggageScope,
    DocCategory,
    EffectiveStatus,
    SourceCatalog,
    SourceDocumentMetadata,
    UsageRights,
    VerificationStatus,
)
from flight_baggage_agent.knowledge.metadata.validator import MetadataValidator, compute_file_sha256
from flight_baggage_agent.knowledge.retrieval.retriever import KnowledgeRetriever, RetrievalQuery

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_DATA_DIR = REPO_ROOT / "scripts" / "data"
if str(SCRIPTS_DATA_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DATA_DIR))

import acquire_source  # noqa: E402
import build_gemini_embeddings  # noqa: E402
import check_freshness  # noqa: E402


def _make_doc(
    source_id: str,
    *,
    effective_status: EffectiveStatus = EffectiveStatus.ACTIVE,
    effective_from: date | None = date(2026, 1, 1),
    effective_to: date | None = None,
    superseded_by: str | None = None,
    document_number: str | None = None,
    collected_date: date = date(2026, 12, 16),
    last_verified_at: date | None = date(2026, 12, 16),
    review_interval_days: int = 90,
    repeals: list[str] | None = None,
    verification_status: VerificationStatus = VerificationStatus.VERIFIED,
    file_path: str = "data/raw/sample.pdf",
    official_url: str | None = "https://caa.gov.vn/sample.pdf",
    sha256: str = "a" * 64,
) -> SourceDocumentMetadata:
    return SourceDocumentMetadata(
        source_id=source_id,
        title=f"Tài liệu {source_id}",
        publisher="Cục HKVN",
        doc_category=DocCategory.NATIONAL_LAW_SECURITY,
        authority_tier=AuthorityTier.MANDATORY_REGULATION,
        scope=ApplicabilityScope(countries=["VN"], baggage_scope=BaggageScope.BOTH),
        collected_date=collected_date,
        effective_from=effective_from,
        effective_to=effective_to,
        effective_status=effective_status,
        superseded_by=superseded_by,
        document_number=document_number,
        last_verified_at=last_verified_at,
        review_interval_days=review_interval_days,
        repeals=repeals or [],
        version="1.0",
        language="vi",
        file_path=file_path,
        official_url=official_url,
        sha256=sha256,
        page_count=5,
        usage_rights=UsageRights.PUBLIC,
        verification_status=verification_status,
    )


def test_temporal_lifecycle_across_all_seven_statuses() -> None:
    draft_doc = _make_doc("d-draft", effective_status=EffectiveStatus.DRAFT)
    suspended_doc = _make_doc("d-susp", effective_status=EffectiveStatus.SUSPENDED)
    assert not draft_doc.is_effective_on(None)
    assert not draft_doc.is_effective_on(date(2026, 12, 16))
    assert not suspended_doc.is_effective_on(None)

    superseded_doc = _make_doc(
        "d-old",
        effective_status=EffectiveStatus.SUPERSEDED,
        effective_from=date(2019, 6, 1),
        effective_to=date(2026, 2, 2),
        superseded_by="d-new",
    )
    assert not superseded_doc.is_effective_on(None)
    assert not superseded_doc.is_effective_on(date(2026, 3, 1))
    assert superseded_doc.is_effective_on(date(2025, 5, 1))  # Historical flight_date!

    future_doc = _make_doc(
        "d-future",
        effective_status=EffectiveStatus.ISSUED_NOT_EFFECTIVE,
        effective_from=date(2099, 1, 1),
    )
    assert not future_doc.is_effective_on(None)
    assert not future_doc.is_effective_on(date(2026, 12, 20))
    assert future_doc.is_effective_on(date(2099, 1, 15))

    partial_doc = _make_doc("d-partial", effective_status=EffectiveStatus.PARTIALLY_REPEALED)
    assert partial_doc.is_effective_on(date(2026, 12, 16))

    stale_doc = _make_doc(
        "d-stale",
        last_verified_at=date(2026, 9, 1),
        review_interval_days=60,
    )
    assert stale_doc.is_stale(date(2026, 12, 16))
    assert not stale_doc.is_stale(date(2026, 10, 15))


def test_validator_flags_stale_partially_repealed_and_repeal_conflicts() -> None:
    old_active = _make_doc(
        "vn-old-tt",
        document_number="81/2014/TT-BGTVT",
        effective_status=EffectiveStatus.ACTIVE,
        sha256="b" * 64,
    )
    new_active = _make_doc(
        "vn-new-tt",
        document_number="48/2026/TT-BXD",
        repeals=["81/2014/TT-BGTVT"],
        last_verified_at=date(2026, 1, 1),
        review_interval_days=30,
        sha256="c" * 64,
    )
    partial_doc = _make_doc(
        "vn-partial",
        effective_status=EffectiveStatus.PARTIALLY_REPEALED,
        sha256="d" * 64,
    )
    catalog = SourceCatalog(
        catalog_version="0.1.0",
        updated_at=date(2026, 12, 16),
        documents=[old_active, new_active, partial_doc],
    )
    validator = MetadataValidator(REPO_ROOT, reference_date=date(2026, 12, 16))
    report = validator.validate_all(catalog, verify_files_on_disk=False)

    err_codes = {e.code for e in report.errors}
    warn_codes = {w.code for w in report.warnings}
    assert "repealed_target_still_active" in err_codes
    assert "source_stale" in warn_codes
    assert "document_partially_repealed" in warn_codes


def test_legal_heading_detection_and_hierarchical_article_chunking() -> None:
    page_text = "\n".join(
        [
            "Chương II",
            "Mục 1. Quy định chung",
            "Điều 5. Quy định hành lý xách tay.",
            "Nội dung điều năm về kích thước hành lý xách tay tiêu chuẩn.",
            "Điều 6. Miễn thuế đối với hành lý.",
            "Hành khách nhập cảnh được miễn thuế định mức quy định.",
        ]
    )
    headings = detect_headings(page_text)
    assert "Chương II" in headings
    assert "Mục 1. Quy định chung" in headings
    assert "Điều 5. Quy định hành lý xách tay." in headings
    assert "Điều 6. Miễn thuế đối với hành lý." in headings

    doc = _make_doc("vn-law-test")
    chunker = HeadingTableChunker(target_chars=2000, min_chunk_chars=120)
    chunks = chunker.chunk_document(
        doc,
        [ExtractedPage(source_id=doc.source_id, page_number=4, text=page_text, detected_headings=headings)],
    )
    assert len(chunks) >= 2
    d6_chunks = [c for c in chunks if "Điều 6" in c.text]
    assert len(d6_chunks) == 1
    assert d6_chunks[0].locator.section_path == [
        "Chương II",
        "Mục 1. Quy định chung",
        "Điều 6. Miễn thuế đối với hành lý.",
    ]


def test_retriever_temporal_queries_and_freshness_warning() -> None:
    doc_old = _make_doc(
        "law-2019",
        effective_from=date(2019, 6, 1),
        effective_to=date(2026, 2, 2),
        effective_status=EffectiveStatus.SUPERSEDED,
        superseded_by="law-2026",
        sha256="e" * 64,
    )
    doc_new = _make_doc(
        "law-2026",
        effective_from=date(2026, 2, 3),
        last_verified_at=date(2026, 1, 1),
        review_interval_days=30,
        verification_status=VerificationStatus.PRELIMINARY,
        sha256="f" * 64,
    )
    doc_future = _make_doc(
        "law-2027",
        effective_from=date(2027, 3, 1),
        effective_status=EffectiveStatus.ISSUED_NOT_EFFECTIVE,
        sha256="1" * 64,
    )
    catalog = SourceCatalog(
        catalog_version="0.1.0",
        updated_at=date(2026, 12, 16),
        documents=[doc_old, doc_new, doc_future],
    )
    chunker = HeadingTableChunker()
    chunks = (
        chunker.chunk_document(doc_old, [ExtractedPage(source_id="law-2019", page_number=1, text="Quy định an ninh hành lý xách tay năm 2019 pin dự phòng.")])
        + chunker.chunk_document(doc_new, [ExtractedPage(source_id="law-2026", page_number=1, text="Quy định an ninh hành lý xách tay năm 2026 pin dự phòng.")])
        + chunker.chunk_document(doc_future, [ExtractedPage(source_id="law-2027", page_number=1, text="Quy định an ninh hành lý xách tay năm 2027 pin dự phòng.")])
    )
    retriever = KnowledgeRetriever(catalog=catalog, chunks=chunks)

    # Current query (2026-12-16): excludes 2019 superseded & 2027 issued_not_effective, flags stale+preliminary 2026 doc
    res_now = retriever.retrieve(
        RetrievalQuery(query_text="pin dự phòng hành lý xách tay", flight_date=date(2026, 12, 16), top_k=5)
    )
    assert [h.document.source_id for h in res_now.hits] == ["law-2026"]
    assert "law-2019" in res_now.filtered_outdated_sources
    assert "law-2027" in res_now.filtered_outdated_sources
    assert "law-2026" in res_now.stale_sources
    assert "law-2026" in res_now.unverified_sources
    assert res_now.freshness_warning is not None

    # Historical flight_date (2025-05-01): retrieves law-2019
    res_past = retriever.retrieve(
        RetrievalQuery(query_text="pin dự phòng hành lý xách tay", flight_date=date(2025, 5, 1), top_k=5)
    )
    assert [h.document.source_id for h in res_past.hits] == ["law-2019"]

    # Future flight_date (2027-04-01): retrieves both active 2026 and future 2027
    res_future = retriever.retrieve(
        RetrievalQuery(query_text="pin dự phòng hành lý xách tay", flight_date=date(2027, 4, 1), top_k=5)
    )
    assert {"law-2026", "law-2027"} == {h.document.source_id for h in res_future.hits}


def test_supersede_and_mark_verified_preserve_audit_history(tmp_path: Path) -> None:
    old_file = tmp_path / "data" / "raw" / "old_rule.txt"
    old_file.parent.mkdir(parents=True, exist_ok=True)
    old_file.write_text("Old aviation rule content v1", encoding="utf-8")

    new_file = tmp_path / "downloads" / "new_rule.txt"
    new_file.parent.mkdir(parents=True, exist_ok=True)
    new_file.write_text("New aviation rule content v2", encoding="utf-8")

    catalog_path = tmp_path / "catalog.json"
    old_doc = _make_doc(
        "old-rule-2019",
        document_number="13/2019/TT-BGTVT",
        effective_from=date(2019, 6, 1),
        file_path="data/raw/old_rule.txt",
        sha256=compute_file_sha256(old_file),
    )
    catalog_path.write_text(
        json.dumps(
            SourceCatalog(catalog_version="0.1.0", updated_at=date(2026, 12, 16), documents=[old_doc]).model_dump(mode="json"),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    updated_old, new_doc = acquire_source.supersede_document_in_catalog(
        old_source_id="old-rule-2019",
        new_source_file=new_file,
        new_source_id="new-rule-2026",
        title="Thông tư mới 2026",
        publisher="Bộ Công an",
        doc_category=DocCategory.NATIONAL_LAW_SECURITY,
        authority_tier=AuthorityTier.MANDATORY_REGULATION,
        new_effective_from=date(2026, 2, 3),
        document_number="14/2026/TT-BCA",
        target_subdir="data/raw",
        catalog_path=catalog_path,
        repo_root=tmp_path,
    )
    assert updated_old.effective_status == EffectiveStatus.SUPERSEDED
    assert updated_old.superseded_by == "new-rule-2026"
    assert updated_old.effective_to == date(2026, 2, 2)
    assert old_file.is_file()  # Audit raw file preserved!
    assert "13/2019/TT-BGTVT" in new_doc.repeals

    marked = acquire_source.mark_verified_in_catalog(
        catalog_path=catalog_path,
        source_id="new-rule-2026",
        verified_date=date(2026, 12, 20),
    )
    assert marked == ["new-rule-2026"]


def test_freshness_radar_parsers_and_url_drift(tmp_path: Path) -> None:
    html_local = tmp_path / "data" / "raw" / "vna.html"
    html_local.parent.mkdir(parents=True, exist_ok=True)
    html_local.write_text(
        "<html><body><nav>menu</nav><main><p>Hành lý xách tay tối đa 12kg</p></main><script>ts=1</script></body></html>",
        encoding="utf-8",
    )
    doc_same = _make_doc(
        "vna-test",
        file_path="data/raw/vna.html",
        official_url="https://example.org/vna-baggage",
        sha256=compute_file_sha256(html_local),
    )
    catalog = SourceCatalog(catalog_version="0.1.0", updated_at=date(2026, 12, 16), documents=[doc_same])

    def handler(request: httpx.Request) -> httpx.Response:
        if "vna-baggage" in str(request.url):
            return httpx.Response(
                200,
                text="<html><body><nav>other menu</nav><main><p>Hành lý xách tay tối đa 10kg (cập nhật)</p></main><script>ts=99</script></body></html>",
            )
        return httpx.Response(
            200,
            text="""
            <html><body>
              <a href="https://caa.gov.vn/van-ban/3557-ct-chk.htm">Chỉ thị số 3557/CT-CHK về an toàn vận chuyển sạc dự phòng pin lithium</a>
              <a href="https://caa.gov.vn/van-ban/48-2026-tt-bxd.htm">Thông tư số 48/2026/TT-BXD về vận tải hàng không</a>
              <a href="https://caa.gov.vn/van-ban/999-bao-tri.htm">Quy định bảo trì đường cất hạ cánh</a>
            </body></html>
            """,
        )

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        drift = check_freshness.check_public_urls(catalog, repo_root=tmp_path, client=client)
        assert drift[0]["drift_status"] == "CONTENT_CHANGED"

        radar = check_freshness.scan_caav_radar(
            catalog,
            radar_urls=("https://caa.gov.vn/van-ban.htm",),
            client=client,
        )
        found_nums = {c["document_number"] for c in radar["candidates"]}
        assert "3557/CT-CHK" in found_nums
        assert "48/2026/TT-BXD" in found_nums
        assert len(radar["candidates"]) == 2


def test_incremental_gemini_embedding_reuses_unchanged_vectors(tmp_path: Path) -> None:
    npz_path = tmp_path / "embeddings_gemini_v0.npz"
    manifest_path = tmp_path / "index_manifest_gemini.json"

    old_vec_1 = np.ones((768,), dtype=np.float32) * 0.25
    text_1 = "Chunk không đổi"
    text_2 = "Chunk mới cập nhật"
    np.savez_compressed(
        npz_path,
        chunk_ids=np.asarray(["c-1"]),
        text_hashes=np.asarray([build_gemini_embeddings.compute_text_hash(text_1)]),
        vectors=np.asarray([old_vec_1], dtype=np.float16),
    )
    manifest_path.write_text(
        json.dumps({"model_name": "gemini-embedding-001", "dimension": 768}),
        encoding="utf-8",
    )

    class StubEmbedder:
        def __init__(self) -> None:
            self.calls: list[list[str]] = []

        def embed_texts(self, texts: list[str], *, task_type: str = "RETRIEVAL_DOCUMENT") -> tuple[np.ndarray, int]:
            self.calls.append(list(texts))
            mat = np.full((len(texts), 768), 0.75, dtype=np.float32)
            return mat, 1

    stub = StubEmbedder()
    by_hash, by_id = build_gemini_embeddings.load_reusable_embeddings(
        npz_path,
        manifest_path,
        expected_model="gemini-embedding-001",
        expected_dim=768,
    )
    mat_fp16, hashes, reused, newly_emb, reqs = build_gemini_embeddings.build_incremental_vectors(
        [("c-1", text_1), ("c-2", text_2)],
        cached_by_hash=by_hash,
        cached_by_id=by_id,
        embedder=stub,
        task_type="RETRIEVAL_DOCUMENT",
        dimension=768,
    )
    assert reused == 1
    assert newly_emb == 1
    assert reqs == 1
    assert stub.calls == [[text_2]]
    assert mat_fp16.shape == (2, 768)
    assert np.allclose(mat_fp16[0].astype(np.float32), 0.25, atol=1e-3)
    assert np.allclose(mat_fp16[1].astype(np.float32), 0.75, atol=1e-3)


def test_short_tail_and_combining_diacritics_do_not_merge_adjacent_articles():
    text = "**Điều 12. Tiêu đề**\n12.4. Cuối.\n**Điều 13. Mới**\n13.1. Đầu."
    assert detect_headings(text) == ["Điều 12. Tiêu đề", "Điều 13. Mới"]
    assert detect_headings("Article 7.5, see above\nArticle 8. Baggage") == ["Article 8. Baggage"]
    doc = _make_doc("vn-law-test")
    left, right = HeadingTableChunker().chunk_document(doc, [ExtractedPage(doc.source_id, 1, text)])
    assert "12.4." in left.text and "13.1." not in left.text
    assert "13.1." in right.text and "12.4." not in right.text
    assert right.locator.section_title == "Điều 13. Mới"
