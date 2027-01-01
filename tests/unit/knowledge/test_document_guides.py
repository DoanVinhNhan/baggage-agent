"""Offline navigation checks against saved pages, never a live OpenRouter call."""
import importlib.util
import json
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from flight_baggage_agent.knowledge.ingestion.pdf_extractor import DocumentExtractor, ExtractedPage
from flight_baggage_agent.knowledge.ingestion.pipeline import content_pages
from flight_baggage_agent.knowledge.metadata.schema import (
    AuthorityTier, DocCategory, ExtractionMethod, UsageRights,
)

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("build_document_guides", ROOT / "scripts/data/build_document_guides.py")
guides = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = guides
spec.loader.exec_module(guides)


@pytest.fixture(scope="module")
def corpus():
    pages = guides.load_pages(ROOT)
    return pages, guides.load_sources(ROOT, pages)


def test_html_preserves_wrapped_article_and_faq(tmp_path):
    path = tmp_path / "article.html"
    path.write_text(
        '<body class="sidebar-mini"><form><nav>MENU</nav><main>'
        '<div class="content-sidebar-wrap"><h2><button aria-controls="one">Câu hỏi</button></h2>'
        '<p>Thông tin hành lý</p></div><div class="pagefeedbackform">RATING</div>'
        '</main></form></body>', encoding="utf-8"
    )
    page, = DocumentExtractor()._extract_html(SimpleNamespace(source_id="sample"), path)
    assert "Câu hỏi" in page.text and "Thông tin hành lý" in page.text
    assert "MENU" not in page.text and "RATING" not in page.text


def test_reject_empty_html(tmp_path):
    path = tmp_path / "empty.html"
    path.write_text("<body><nav>Menu</nav><script>no()</script></body>")
    with pytest.raises(ValueError, match="HTML"):
        DocumentExtractor()._extract_html(SimpleNamespace(source_id="sample"), path)


def test_ocr_comments_are_removed_and_pages_keep_original_numbers():
    pages = [ExtractedPage("test", 1, ""), ExtractedPage("test", 2, "2"),
             ExtractedPage("test", 3, "Quy định\n## Ghi chú kỹ thuật khi dùng làm nguồn dữ liệu\nfoo",
                           extraction_method=ExtractionMethod.OPENCODE_VLM_OCR)]
    result = content_pages("different-edition", pages)
    assert [(p.page_number, p.text) for p in result] == [(3, "Quy định")]


def test_corpus_has_one_guide_per_document_and_real_page_anchors(corpus):
    pages, docs = corpus
    folder = ROOT / "data/processed/document_guides"
    assert {p.stem for p in folder.glob("*.json")} == {d.source_id for d, _ in docs}
    for d, chunks in docs:
        guide = json.loads((folder / (d.source_id + ".json")).read_bytes())
        guides.verify(d, chunks, guide, pages)
        assert guide["summary"].strip() and guide["outline"]
    for key in [("kh-guide", 1), ("kh-guide", 2), ("in-customs", 2), ("in-customs", 4), ("it-charter", 50)]:
        assert key not in pages
    assert ("kh-guide", 3) in pages


def test_fail_on_fabricated_line_and_resolve_actual_line(corpus):
    _, docs = corpus
    doc, chunks = docs[0]
    _, lookup = guides.numbered_input(chunks)
    choice = guides.SelectionList(summary="Tóm tắt nội dung dùng để kiểm thử định vị dòng.",
                                  outline=[guides.Selection(title="Tiêu đề", line=0)])
    draft = guides.resolve_lines(choice, lookup)
    assert draft.outline[0].anchor in guides.body(chunks[0])
    assert guides.bind(doc, chunks, draft)["outline"][0]["first_chunk_id"] == chunks[0].chunk_id
    choice.outline[0].line = len(lookup)
    with pytest.raises(ValueError, match="không tồn tại"):
        guides.resolve_lines(choice, lookup)


def test_reject_stale_guide_or_incorrect_page(corpus):
    pages, docs = corpus
    d, chunks = docs[0]
    guide = json.loads((ROOT / f"data/processed/document_guides/{d.source_id}.json").read_bytes())
    for key in ["anchor", "last_chunk_id", "page_end"]:
        invalid = deepcopy(guide)
        invalid["outline"][0][key] = 100000 if key == "page_end" else "incorrect-point"
        with pytest.raises(ValueError):
            guides.verify(d, chunks, invalid, pages)
    with pytest.raises(ValueError):
        guides.verify(d, chunks, dict(guide, chunks_sha256="old"), pages)
    first = guide["outline"][0]
    with pytest.raises(ValueError, match="lệch trang"):
        guides.verify(d, chunks, guide, {(d.source_id, first["page_start"]): "other text"})


def test_block_nonpublic_and_technical_sources(corpus):
    doc, _ = corpus[1][0]
    assert guides.public(doc)
    for change in [
        {"usage_rights": UsageRights.RESTRICTED},
        {"doc_category": DocCategory.TECHNICAL_INTEGRATION},
        {"authority_tier": AuthorityTier.INTERNAL_TECHNICAL},
        {"file_path": "human-doc/project.pdf"},
    ]:
        assert not guides.public(doc.model_copy(update=change))


def test_reviewed_line_must_match_source_and_follow_previous_boundary():
    pages = {2: "Tên tài liệu\nA\n\nNội dung\nB"}
    first = dict(page_start=2, line_start=1, anchor="Tên tài liệu\nA", title="Một")
    last = dict(page_start=2, line_start=5, anchor="B", title="Hai")
    assert guides.reviewed_starts({"outline": [first, last]}, pages) == {2: {1: "Một", 5: "Hai"}}
    for bad in (dict(last, line_start=4), dict(last, line_start=8), first,
                dict(last, anchor="C"), dict(last, line_start=None)):
        with pytest.raises(ValueError):
            guides.reviewed_starts({"outline": [first, bad]}, pages)


def test_rebuild_from_saved_pages_reproduces_all_reviewed_passages(corpus):
    from flight_baggage_agent.knowledge.ingestion.chunker import HeadingTableChunker
    from flight_baggage_agent.knowledge.metadata.schema import ComputeBackend

    pages, docs = corpus
    grouped = {}
    with (ROOT / "data/processed/pages.jsonl").open(encoding="utf-8") as stream:
        for row in map(json.loads, stream):
            row["extraction_method"] = ExtractionMethod(row["extraction_method"])
            row["compute_backend"] = ComputeBackend(row["compute_backend"])
            grouped.setdefault(row["source_id"], []).append(ExtractedPage(**row))
    for doc, saved in docs:
        guide = json.loads((ROOT / f"data/processed/document_guides/{doc.source_id}.json").read_bytes())
        starts = guides.reviewed_starts(
            guide, {p: text for (sid, p), text in pages.items() if sid == doc.source_id}
        )
        if starts:
            rebuilt = HeadingTableChunker().chunk_document(
                doc, grouped[doc.source_id], section_starts=starts
            )
            assert rebuilt == saved, doc.source_id
