"""Unit tests for Stage 2: OpenCode Free OCR, PrivacyGuard, AdaptivePageRouter, Ingestion & Colab Offload."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import subprocess
from datetime import date
from pathlib import Path

import pytest

from flight_baggage_agent.knowledge.ingestion.chunker import HeadingTableChunker
from flight_baggage_agent.knowledge.ingestion.opencode_ocr import (
    OpenCodeVisionOCR,
    PrivacyGuard,
    resolve_live_free_vision_models,
)
from flight_baggage_agent.knowledge.ingestion.pdf_extractor import (
    AdaptivePageRouter,
    DocumentExtractor,
    ExtractedPage,
)
from flight_baggage_agent.knowledge.ingestion.pipeline import IngestionPipeline
from flight_baggage_agent.knowledge.metadata.schema import (
    ApplicabilityScope,
    AuthorityTier,
    BaggageScope,
    DocCategory,
    SourceCatalog,
    SourceDocumentMetadata,
    UsageRights,
    VerificationStatus,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _doc(usage_rights: UsageRights, file_path: str = "human-doc/baggage-agent-plan.pdf") -> SourceDocumentMetadata:
    return SourceDocumentMetadata(
        source_id="test-doc-01",
        title="Tài liệu kiểm thử",
        publisher="Test",
        doc_category=DocCategory.PROJECT_SPECIFICATION,
        authority_tier=AuthorityTier.MANDATORY_REGULATION,
        scope=ApplicabilityScope(countries=["VN"], baggage_scope=BaggageScope.BOTH),
        collected_date=date(2026, 12, 15),
        version="1.0",
        language="vi",
        file_path=file_path,
        sha256="c" * 64,
        usage_rights=usage_rights,
        verification_status=VerificationStatus.PRELIMINARY,
    )


def test_privacy_guard_blocks_non_public_docs() -> None:
    PrivacyGuard.ensure_allowed(_doc(UsageRights.PUBLIC))
    PrivacyGuard.ensure_allowed(_doc(UsageRights.PUBLIC_GUIDANCE_ONLY))

    for blocked in (UsageRights.INTERNAL_NON_SECRET, UsageRights.LICENSED, UsageRights.RESTRICTED):
        with pytest.raises(PermissionError, match="PrivacyGuard"):
            PrivacyGuard.ensure_allowed(_doc(blocked))


def test_resolve_live_free_vision_models_filters_deprecated_and_paid(tmp_path: Path) -> None:
    fake_api = {
        "opencode": {
            "models": {
                "nemotron-3.5-super-vl-free": {
                    "cost": {"input": 0},
                    "modalities": {"input": ["text", "image"]},
                },
                "kimi-k2.5-free": {
                    "status": "deprecated",
                    "cost": {"input": 0},
                    "modalities": {"input": ["text", "image"]},
                },
                "gemini-4-carbon": {
                    "cost": {"input": 1.25},
                    "modalities": {"input": ["text", "image", "pdf"]},
                },
                "text-only-free": {
                    "cost": {"input": 0},
                    "modalities": {"input": ["text"]},
                },
            }
        }
    }
    models = resolve_live_free_vision_models(
        cache_dir=tmp_path,
        http_get=lambda _url: fake_api,
    )
    assert models == ["nemotron-3.5-super-vl-free"]


def test_opencode_ocr_caches_by_sha256_and_falls_back_across_models(tmp_path: Path) -> None:
    calls: list[str] = []

    async def fake_transport(model: str, _img: bytes, _prompt: str) -> str:
        calls.append(model)
        if model == "nemotron-3.5-super-vl-free":
            raise RuntimeError("429 rate limit")
        return "| Danh mục | Giới hạn |\n| --- | --- |\n| Pin dự phòng | <= 100Wh |"

    client = OpenCodeVisionOCR(
        cache_dir=tmp_path / "ocr_cache",
        models=["nemotron-3.5-super-vl-free", "deepseek-v4.1-flash-free"],
        transport=fake_transport,
    )
    doc = _doc(UsageRights.PUBLIC)
    img_bytes = b"fake-png-bytes-page-7"

    first = asyncio.run(client.ocr_image(img_bytes, doc=doc))
    assert not first.cache_hit
    assert first.model == "deepseek-v4.1-flash-free"
    assert calls == ["nemotron-3.5-super-vl-free", "deepseek-v4.1-flash-free"]

    # Second run must hit deterministic SHA-256 disk cache without calling transport again.
    second = asyncio.run(client.ocr_image(img_bytes, doc=doc))
    assert second.cache_hit
    assert second.markdown == first.markdown
    assert len(calls) == 2


def test_adaptive_page_router_triggers_only_when_needed() -> None:
    router = AdaptivePageRouter()
    pub_doc = _doc(UsageRights.PUBLIC)
    internal_doc = _doc(UsageRights.INTERNAL_NON_SECRET)

    assert router.decide(
        extracted_text="Quyết định 1541/QĐ-CHK về danh mục vật phẩm nguy hiểm " * 3,
        image_count=0,
        raw_tables=[],
        has_horizontal_rules=False,
        ocr_mode="auto",
        doc=pub_doc,
    ).use_ocr is False

    # Scanned image page -> trigger OCR
    scan_decision = router.decide(
        extracted_text="Trang 1",
        image_count=1,
        raw_tables=[],
        has_horizontal_rules=False,
        ocr_mode="auto",
        doc=pub_doc,
    )
    assert scan_decision.use_ocr is True
    assert scan_decision.reason == "scanned_or_image_page"

    # Non-public document must NEVER trigger third-party free cloud OCR
    assert router.decide(
        extracted_text="",
        image_count=1,
        raw_tables=[],
        has_horizontal_rules=False,
        ocr_mode="auto",
        doc=internal_doc,
    ).use_ocr is False


def test_deterministic_ingestion_on_public_digital_pdfs(tmp_path: Path) -> None:
    # Exercise five text PDFs offline, independently of image-only documents requiring OCR.
    source_ids = {"vn-caav-ct-3557-lithium", "au-passenger-card-vi",
                  "sg-hsa-personal-medication-form", "de-customs", "eaeu-allowance"}
    catalog = json.loads((REPO_ROOT / "data/raw/catalog.json").read_bytes())
    catalog["documents"] = [d for d in catalog["documents"] if d["source_id"] in source_ids]
    catalog_path = tmp_path / "catalog.json"
    catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
    out1 = tmp_path / "run1"
    out2 = tmp_path / "run2"
    pipeline = IngestionPipeline(REPO_ROOT, extractor=DocumentExtractor())

    sum1, rep1 = pipeline.run(
        catalog_path=catalog_path,
        output_dir=out1,
        ocr_mode="never",
    )
    sum2, _ = pipeline.run(
        catalog_path=catalog_path,
        output_dir=out2,
        ocr_mode="never",
    )

    assert rep1.is_valid
    assert sum1.document_count == len(source_ids)
    assert sum1.valid_locator_rate == 1.0
    assert sum1.chunks_sha256 == sum2.chunks_sha256

    chunks_text = (out1 / "chunks.jsonl").read_text(encoding="utf-8")
    assert "trong hành lý của hành khách" in chunks_text
    assert "tronghành" not in chunks_text


def test_merged_html_headers_and_row_labels_survive_chunk_boundaries(tmp_path):
    doc = _doc(UsageRights.PUBLIC)
    src = tmp_path / "rules.html"
    src.write_text(
        '<table><tr><th rowspan="2">Vật</th><th colspan="2">Cho phép</th>'
        '<th rowspan="2">Phê duyệt</th></tr><tr><th>Ký gửi</th><th>Xách tay</th></tr>'
        '<tr><td colspan="4">Nhóm A</td></tr>'
        '<tr><td rowspan="2">Pin</td><td>Không</td><td>Có</td><td>Không</td></tr>'
        '<tr><td>Có</td><td>Không</td><td>' + 'x'*320 + '</td></tr></table>'
        '<p>Kết thúc.</p>', encoding="utf-8",
    )
    pages = DocumentExtractor()._extract_html(doc, src)
    chunks = HeadingTableChunker(target_chars=110, min_chunk_chars=20).chunk_document(doc, pages)
    table = [c for c in chunks if c.has_markdown_table]
    assert len(table) >= 2
    for chunk in table:
        assert "Vật | Cho phép / Ký gửi | Cho phép / Xách tay | Phê duyệt" in chunk.text
        assert "Nhóm A" in chunk.text
    assert "Pin | Có | Không | " + "x"*320 in table[-1].text
    assert "Pin | Không | Có | Không" in pages[0].text
    assert "Kết thúc." in chunks[-1].text


def test_numbered_group_label_stops_at_the_next_numbered_item():
    from flight_baggage_agent.knowledge.ingestion.chunker import _split_oversized_block

    header = "Vật phẩm | Ký gửi | Xách tay\n---|---|---"
    group = "13) Diêm, bật lửa |  |"
    block = "\n".join([
        header, group, "Diêm | Có | " + "a" * 80,
        "Bật lửa | Không | " + "b" * 80, "14) Thiết bị | Có | " + "c" * 80,
        "15) Ba lô | Có | " + "d" * 80,
    ])
    parts = _split_oversized_block(block, 170)
    assert all(part.startswith(header) for part in parts)
    assert group in next(part for part in parts if "Bật lửa |" in part)
    for item in ("14) Thiết bị", "15) Ba lô"):
        assert group not in next(part for part in parts if item in part)


def test_irregular_table_retains_source_instead_of_guessing_columns(tmp_path):
    doc = _doc(UsageRights.PUBLIC)
    src = tmp_path / "odd.html"
    src.write_text('<table><tr><th>Hãng</th><th>Giá</th></tr>'
                   '<tr><td rowspan="42">VN</td><td>125</td></tr>'
                   '<tr><td>315</td></tr></table>', encoding="utf-8")
    text = DocumentExtractor()._extract_html(doc, src)[0].text
    assert "125" in text and "315" in text and text.count("VN") == 1


def test_chunker_preserves_markdown_tables_and_infers_scope_conservatively() -> None:
    doc = _doc(UsageRights.PUBLIC)
    page = ExtractedPage(
        source_id=doc.source_id,
        page_number=3,
        text=(
            "1.1 Quy định hành lý xách tay\n\n"
            "| Vật phẩm | Giới hạn |\n"
            "| --- | --- |\n"
            "| Pin dự phòng | <= 100Wh |\n"
            "| Chất lỏng | <= 100ml |\n"
        ),
        detected_headings=["1.1 Quy định hành lý xách tay"],
    )
    chunks = HeadingTableChunker(target_chars=120, min_chunk_chars=30).chunk_document(doc, [page])
    assert len(chunks) == 1
    assert chunks[0].has_markdown_table is True
    assert "| Pin dự phòng | <= 100Wh |" in chunks[0].text
    assert "| Chất lỏng | <= 100ml |" in chunks[0].text
    assert chunks[0].baggage_scope == BaggageScope.CABIN


def test_colab_offload_whitelist_and_guaranteed_stop_on_failure(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location(
        "colab_offload", REPO_ROOT / "scripts" / "data" / "colab_offload.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # Whitelist blocks sensitive markers
    assert mod.is_forbidden_path(".env") is True
    assert mod.is_forbidden_path(".env.staging") is True
    assert mod.is_forbidden_path("team.credential") is True
    assert mod.is_forbidden_path("team.identity-secret") is True
    assert mod.is_forbidden_path("agent-team_2_baggage.json") is True
    assert mod.is_forbidden_path("data/raw/catalog.json") is False

    # Build a minimal safe repo root
    (tmp_path / "scripts" / "data").mkdir(parents=True)
    (tmp_path / "scripts" / "data" / "colab_gpu_job.py").write_text("print('ok')", encoding="utf-8")
    (tmp_path / "data" / "raw").mkdir(parents=True)
    (tmp_path / "data" / "raw" / "catalog.json").write_text(
        '{"catalog_version": "0.1.0", "updated_at": "2026-12-15", "documents": []}',
        encoding="utf-8",
    )
    # Create decoy secret files that must NEVER appear in the bundle
    (tmp_path / ".env").write_text("SECRET=123", encoding="utf-8")
    (tmp_path / "agent-team_2_baggage.json").write_text("{}", encoding="utf-8")

    bundle = tmp_path / "out.tar.gz"
    bundled = mod.build_upload_bundle(tmp_path, bundle, task="embed")
    assert all(not mod.is_forbidden_path(p) for p in bundled)

    # Simulate failure on `colab exec` -> `colab stop` MUST still run in finally!
    recorded: list[list[str]] = []

    def failing_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        recorded.append(cmd)
        if cmd[:2] == ["colab", "exec"]:
            raise subprocess.CalledProcessError(1, cmd)
        return subprocess.CompletedProcess(cmd, 0)

    with pytest.raises(subprocess.CalledProcessError):
        mod.run_colab_offload(
            repo_root=tmp_path,
            task="embed",
            gpu="T4",
            session_name="test-session",
            runner=failing_runner,
        )

    assert ["colab", "new", "-s", "test-session", "--gpu", "T4"] in recorded
    assert ["colab", "stop", "-s", "test-session"] in recorded
