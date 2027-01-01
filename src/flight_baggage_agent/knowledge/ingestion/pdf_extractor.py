"""Adaptive PDF & HTML extractor with Vietnamese spacing preservation and OCR routing.

Design rule learned from inspecting ``baggage-agent-plan.pdf``:
- ``fitz`` (PyMuPDF) ``get_text()`` can glue accented Vietnamese words together
  (e.g. ``Kếhoạch``). Therefore text & table extraction ALWAYS uses ``pdfplumber``
  with ``x_tolerance=2``, while ``fitz`` is used strictly for fast image counting
  and rendering 200 DPI PNGs when OpenCode Vision OCR is triggered.
"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import pymupdf as fitz
import html2text
import pdfplumber
from bs4 import BeautifulSoup

from flight_baggage_agent.knowledge.ingestion.opencode_ocr import (
    OpenCodeVisionOCR,
    PrivacyGuard,
)
from flight_baggage_agent.knowledge.metadata.schema import (
    ComputeBackend,
    ExtractionMethod,
    SourceDocumentMetadata,
)

OCRMode = Literal["auto", "never", "always"]

_HEADING_RE = re.compile(
    r"^(?:(\d+(?:\.\d+){0,3})|([IVXLCDM]{1,6})\.)\s+([^\d\W].{2,120})$",
    re.IGNORECASE,
)
_LEGAL_HEADING_RE = re.compile(
    r"^(?:(?:Chương|Phần|Mục|Điều|Phụ\s+lục)\s+[\dIVXLCDM]+(?:[.\s:–-].*)?"
    r"|Article\s+\d+\.(?:\s+.+)?)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PageRoutingDecision:
    use_ocr: bool
    reason: str


@dataclass(frozen=True)
class ExtractedPage:
    source_id: str
    page_number: int
    text: str
    markdown_tables: list[str] = field(default_factory=list)
    detected_headings: list[str] = field(default_factory=list)
    extraction_method: ExtractionMethod = ExtractionMethod.PDFPLUMBER_LAYOUT
    compute_backend: ComputeBackend = ComputeBackend.LOCAL_CPU
    ocr_model: str | None = None
    routing_reason: str = "clean_digital_text"


class AdaptivePageRouter:
    """Decides whether a PDF page needs OpenCode Vision OCR upgrade."""

    def __init__(self, *, min_clean_chars: int = 80, max_mojibake_ratio: float = 0.03) -> None:
        self.min_clean_chars = min_clean_chars
        self.max_mojibake_ratio = max_mojibake_ratio

    @staticmethod
    def _mojibake_ratio(text: str) -> float:
        if not text:
            return 0.0
        bad = text.count("\ufffd") + sum(1 for ch in text if ord(ch) in range(0x0080, 0x00C0))
        return bad / max(len(text), 1)

    @staticmethod
    def _looks_like_broken_table(tables: list[list[list[str | None]]]) -> bool:
        for table in tables:
            if not table:
                continue
            col_counts = [len(row) for row in table]
            if max(col_counts, default=0) >= 6:
                short_cells = sum(
                    1
                    for row in table
                    for cell in row
                    if cell and 0 < len(cell.strip()) <= 3
                )
                total_cells = sum(len(row) for row in table)
                if total_cells > 0 and (short_cells / total_cells) > 0.35:
                    return True
        return False

    def decide(
        self,
        *,
        extracted_text: str,
        image_count: int,
        raw_tables: list[list[list[str | None]]],
        has_horizontal_rules: bool,
        ocr_mode: OCRMode,
        doc: SourceDocumentMetadata,
    ) -> PageRoutingDecision:
        if ocr_mode == "never":
            return PageRoutingDecision(use_ocr=False, reason="ocr_mode_never")

        if not PrivacyGuard.is_allowed_for_free_cloud_ocr(doc):
            return PageRoutingDecision(use_ocr=False, reason="blocked_by_privacy_guard")

        if ocr_mode == "always":
            return PageRoutingDecision(use_ocr=True, reason="ocr_mode_always")

        stripped = extracted_text.strip()
        if len(stripped) < self.min_clean_chars and image_count > 0:
            return PageRoutingDecision(use_ocr=True, reason="scanned_or_image_page")

        if self._mojibake_ratio(stripped) > self.max_mojibake_ratio:
            return PageRoutingDecision(use_ocr=True, reason="vietnamese_encoding_corrupted")

        if self._looks_like_broken_table(raw_tables):
            return PageRoutingDecision(use_ocr=True, reason="broken_complex_table")

        # Heuristic for borderless/booktabs multi-column tables when OCR is available.
        if has_horizontal_rules and not raw_tables and len(stripped) > 200:
            line_lengths = [len(line) for line in stripped.splitlines() if line.strip()]
            multi_space_lines = sum(
                1 for line in stripped.splitlines() if "  " in line.strip()
            )
            if line_lengths and (multi_space_lines / len(line_lengths)) > 0.5:
                return PageRoutingDecision(use_ocr=True, reason="borderless_table_detected")

        return PageRoutingDecision(use_ocr=False, reason="clean_digital_text")


def _clean_cell(cell: str | None) -> str:
    if not cell:
        return ""
    return re.sub(r"\s+", " ", cell).strip().replace("|", "\\|")


def format_table_to_markdown(table: list[list[str | None]]) -> str | None:
    """Convert a pdfplumber grid table into a clean GitHub Flavored Markdown table."""
    cleaned_rows: list[list[str]] = []
    for row in table:
        cells = [_clean_cell(c) for c in row]
        if any(cells):
            cleaned_rows.append(cells)

    if len(cleaned_rows) < 2:
        return None

    col_count = max(len(r) for r in cleaned_rows)
    if col_count < 2:
        return None

    normalized = [r + [""] * (col_count - len(r)) for r in cleaned_rows]
    header = "| " + " | ".join(normalized[0]) + " |"
    sep = "| " + " | ".join(["---"] * col_count) + " |"
    body = ["| " + " | ".join(row) + " |" for row in normalized[1:]]
    return "\n".join([header, sep, *body])


def heading_text(line: str) -> str:
    """Compare headings in NFC without modifying the original text of a passage."""
    line = " ".join(unicodedata.normalize("NFC", line).split()).lstrip("# ")
    return re.sub(r"[*_`]+", "", line).strip()


def detect_headings(text: str) -> list[str]:
    headings: list[str] = []
    for raw_line in text.splitlines():
        line = " ".join(unicodedata.normalize("NFC", raw_line).split())
        if not line or len(line) > 140:
            continue
        if line.startswith("#"):
            headings.append(heading_text(line))
            continue
        plain = re.sub(r"[*_`]+", "", line).strip()
        if not plain:
            continue
        if "..." in plain or ". . ." in plain:
            continue
        if _LEGAL_HEADING_RE.match(plain):
            headings.append(plain)
            continue
        if plain.endswith("."):
            continue
        if _HEADING_RE.match(plain):
            headings.append(plain)
    return headings


def _clean_page_text(raw_text: str) -> str:
    lines = [line.rstrip() for line in raw_text.splitlines()]
    # Collapse excessive blank lines while preserving paragraph & table structure.
    cleaned: list[str] = []
    prev_blank = False
    for line in lines:
        if not line.strip():
            if not prev_blank:
                cleaned.append("")
            prev_blank = True
        else:
            cleaned.append(line)
            prev_blank = False
    return "\n".join(cleaned).strip()


def _expanded_table(table) -> str | None:
    """Keep actual HTML cell boundaries before html2text discards merged cells."""
    rows = table.find_all("tr")
    if len(rows) < 3 or table.find("table") or table.find("caption"):
        return None
    grid: list[dict[int, str]] = [{} for _ in rows]
    header_depth = 1
    group_rows = set()
    for i, row in enumerate(rows):
        col = 0
        for cell in row.find_all(["th", "td"], recursive=False):
            while col in grid[i]:
                col += 1
            try:
                width = int(cell.get("colspan", 1))
                height = int(cell.get("rowspan", 1))
            except (ValueError, TypeError):
                return None
            if not (1 <= width <= 64 and 1 <= height <= len(rows) - i):
                return None
            text = " ".join(cell.get_text(" ", strip=True).split())
            if "|" in text:
                return None
            if i == 0:
                header_depth = max(header_depth, height)
            elif width == len(grid[0]) and width > 1:
                group_rows.add(i)
            for r in range(i, i + height):
                for c in range(col, col + width):
                    if c in grid[r]:
                        return None
                    grid[r][c] = text
            col += width

    columns = len(grid[0])
    if columns < 2 or any(len(row) != columns for row in grid) or header_depth >= len(rows):
        return None
    # Preserve both levels of a merged heading, including columns with no subheading.
    headings = []
    for col in range(columns):
        labels = dict.fromkeys(row[col] for row in grid[:header_depth] if row[col])
        headings.append(" / ".join(labels))
    if not all(headings[1:]) or len(set(headings)) == 1:
        return None
    lines = [" | ".join(headings), "|".join(["---"] * columns)]
    for i, row in enumerate(grid[header_depth:], header_depth):
        cells = [row[c] for c in range(columns)]
        if i in group_rows:
            # A group label spanning the entire table is not a row of answers.
            cells = [cells[0]] + [""] * (columns - 1)
        lines.append(" | ".join(cells).rstrip())
    return "\n".join(lines)


class DocumentExtractor:
    """Extracts structured pages from PDF or HTML documents."""

    def __init__(
        self,
        *,
        router: AdaptivePageRouter | None = None,
        ocr_client: OpenCodeVisionOCR | None = None,
        render_dpi: int = 200,
    ) -> None:
        self.router = router or AdaptivePageRouter()
        self.ocr_client = ocr_client
        self.render_dpi = render_dpi

    def extract_document(
        self,
        doc_meta: SourceDocumentMetadata,
        repo_root: Path,
        *,
        ocr_mode: OCRMode = "auto",
    ) -> list[ExtractedPage]:
        raw_path = repo_root / doc_meta.file_path
        suffix = raw_path.suffix.lower()
        if suffix in {".html", ".htm"}:
            return self._extract_html(doc_meta, raw_path)
        if suffix in {".md", ".txt"}:
            return self._extract_text_file(doc_meta, raw_path)
        return self._extract_pdf(doc_meta, raw_path, ocr_mode=ocr_mode)

    def _extract_html(self, doc_meta: SourceDocumentMetadata, path: Path) -> list[ExtractedPage]:
        html = path.read_text(encoding="utf-8", errors="replace")
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(
            [
                "script",
                "style",
                "noscript",
                "svg",
                "nav",
                "header",
                "footer",
                "aside",
                "select",
                "input",
                "iframe",
            ]
        ):
            tag.decompose()

        # ASP.NET and similar sites wrap the entire article in a form. Keep its text.
        for form in soup.find_all("form"):
            form.unwrap()
        for button in soup.find_all("button"):
            if button.has_attr("aria-controls") or button.find_parent(["h2", "h3", "h4"]):
                button.unwrap()
            else:
                button.decompose()

        # Only remove specific UI nodes, never a layout ancestor such as
        # body.sidebar-mini or div.content-sidebar-wrap.
        for node in soup.select(
            '[role="navigation"], [role="dialog"], .breadcrumb, .breadcrumbs, .navbar, '
            '.cookie-banner, .social-share, .cmp-feedback-form, .pagefeedbackform, '
            '.cmp-experiencefragment--feedback-form, .skip-to-content'
        ):
            if node.parent and node.name not in {"body", "html", "main", "article"}:
                node.decompose()

        # Keep the original converter as fallback for irregular or layout-only tables.
        tables = {}
        for table in soup.find_all("table"):
            if table.find_parent("table") or not table.select_one("[rowspan], [colspan]"):
                continue
            expanded = _expanded_table(table)
            if expanded:
                marker = f"BAGGAGETABLE{len(tables)}END"
                if marker in html:
                    continue
                placeholder = soup.new_tag("p")
                placeholder.string = marker
                table.replace_with(placeholder)
                tables[marker] = expanded

        converter = html2text.HTML2Text()
        converter.ignore_links = True
        converter.ignore_images = True
        converter.body_width = 0

        def render(node):
            markdown = _clean_page_text(converter.handle(str(node)))
            for marker, expanded in tables.items():
                markdown = markdown.replace(marker, expanded)
            return markdown

        root_node = None
        # VNA embeds search, feedback and a second footer inside <main>.
        # Vietjet's article shares the parent of the title wrapper.
        article = soup.select_one("#vna-main .vna-main-content > .cmp-container > .aem-Grid > .container")
        title = soup.select_one("h1[class*='Pages_'], h1[class*='FAQs_']")
        if article is None and title and title.parent and title.parent.parent:
            article = title.parent.parent
        for candidate in (article, soup.find("main"), soup.select_one('[role="main"]'), soup.find("article")):
            if candidate is not None:
                cand_md = render(candidate)
                if len(cand_md) >= 300 or (candidate is article and len(cand_md) >= 100):
                    root_node = cand_md
                    break

        if root_node is not None:
            markdown = root_node
        else:
            markdown = render(soup.body or soup)

        if not markdown.strip():
            raise ValueError(f"Không trích xuất được nội dung HTML cho {doc_meta.source_id}")
        headings = detect_headings(markdown)
        return [
            ExtractedPage(
                source_id=doc_meta.source_id,
                page_number=1,
                text=markdown,
                detected_headings=headings,
                extraction_method=ExtractionMethod.HTML_CLEAN,
                compute_backend=ComputeBackend.LOCAL_CPU,
                routing_reason="html_clean",
            )
        ]

    def _extract_text_file(self, doc_meta: SourceDocumentMetadata, path: Path) -> list[ExtractedPage]:
        content = _clean_page_text(path.read_text(encoding="utf-8", errors="replace"))
        if not content:
            raise ValueError(f"Tệp văn bản rỗng: {doc_meta.source_id}")
        return [
            ExtractedPage(
                source_id=doc_meta.source_id,
                page_number=1,
                text=content,
                detected_headings=detect_headings(content),
                extraction_method=ExtractionMethod.HTML_CLEAN,
                compute_backend=ComputeBackend.LOCAL_CPU,
                routing_reason="plain_text",
            )
        ]

    def _extract_pdf(
        self,
        doc_meta: SourceDocumentMetadata,
        pdf_path: Path,
        *,
        ocr_mode: OCRMode,
    ) -> list[ExtractedPage]:
        draft_pages: list[tuple[int, str, list[str], PageRoutingDecision]] = []
        ocr_candidates: list[tuple[int, bytes]] = []

        with pdfplumber.open(pdf_path) as plumber_pdf, fitz.open(pdf_path) as fitz_doc:
            total = len(plumber_pdf.pages)
            for idx in range(total):
                page_num = idx + 1
                p_page = plumber_pdf.pages[idx]
                f_page = fitz_doc[idx]

                raw_text = p_page.extract_text(x_tolerance=2) or ""
                cleaned_text = _clean_page_text(raw_text)
                raw_tables = p_page.extract_tables() or []
                md_tables = [
                    t for raw_t in raw_tables if (t := format_table_to_markdown(raw_t)) is not None
                ]
                has_h_rules = len(getattr(p_page, "lines", []) or []) >= 2
                p_page.close()
                img_count = len(f_page.get_images(full=False))

                decision = self.router.decide(
                    extracted_text=cleaned_text,
                    image_count=img_count,
                    raw_tables=raw_tables,
                    has_horizontal_rules=has_h_rules,
                    ocr_mode=ocr_mode,
                    doc=doc_meta,
                )

                if decision.use_ocr and self.ocr_client is not None:
                    pix = f_page.get_pixmap(dpi=self.render_dpi)
                    ocr_candidates.append((page_num, pix.tobytes("png")))

                draft_pages.append((page_num, cleaned_text, md_tables, decision))

        ocr_results: dict[int, object] = {}
        if ocr_candidates and self.ocr_client is not None:
            try:
                ocr_results = asyncio.run(
                    self.ocr_client.ocr_batch(ocr_candidates, doc=doc_meta)
                )
            except Exception:
                # Graceful fallback to clean local pdfplumber text if OCR backend is unreachable.
                ocr_results = {}

        final_pages: list[ExtractedPage] = []
        for page_num, cleaned_text, md_tables, decision in draft_pages:
            ocr_res = ocr_results.get(page_num)
            if ocr_res is not None:
                ocr_text = getattr(ocr_res, "markdown", "").strip()
                ocr_model = getattr(ocr_res, "model", None)
                final_pages.append(
                    ExtractedPage(
                        source_id=doc_meta.source_id,
                        page_number=page_num,
                        text=ocr_text or cleaned_text,
                        markdown_tables=[],
                        detected_headings=detect_headings(ocr_text or cleaned_text),
                        extraction_method=ExtractionMethod.OPENCODE_VLM_OCR,
                        compute_backend=ComputeBackend.OPENCODE_FREE_VLM,
                        ocr_model=ocr_model,
                        routing_reason=decision.reason,
                    )
                )
            else:
                merged_text = cleaned_text
                if md_tables:
                    merged_text = (cleaned_text + "\n\n" + "\n\n".join(md_tables)).strip()
                final_pages.append(
                    ExtractedPage(
                        source_id=doc_meta.source_id,
                        page_number=page_num,
                        text=merged_text or f"(Trang {page_num} không có văn bản số)",
                        markdown_tables=md_tables,
                        detected_headings=detect_headings(merged_text),
                        extraction_method=ExtractionMethod.PDFPLUMBER_LAYOUT,
                        compute_backend=ComputeBackend.LOCAL_CPU,
                        routing_reason=decision.reason,
                    )
                )
        return final_pages
