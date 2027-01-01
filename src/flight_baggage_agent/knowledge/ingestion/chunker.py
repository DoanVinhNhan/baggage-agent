"""Deterministic heading-aware & table-aware chunker preserving strict locators."""

from __future__ import annotations

import hashlib
import re

from flight_baggage_agent.knowledge.ingestion.pdf_extractor import (
    ExtractedPage, detect_headings, heading_text,
)
from flight_baggage_agent.knowledge.metadata.schema import (
    BaggageScope,
    ChunkLocator,
    DocumentChunk,
    SourceDocumentMetadata,
)

PIPELINE_VERSION = "0.1.0"

_CABIN_HINTS = ("xách tay", "cabin", "carry-on", "carry on", "khoang hành khách")
_CHECKED_HINTS = ("ký gửi", "checked", "khoang hàng", "hold baggage")


_LEGAL_LVL1_RE = re.compile(r"^(?:Chương|Phần|Phụ\s+lục)\s+[\dIVXLCDM]+\b", re.IGNORECASE)
_LEGAL_LVL2_RE = re.compile(r"^Mục\s+[\dIVXLCDM]+\b", re.IGNORECASE)
_LEGAL_LVL3_RE = re.compile(r"^(?:Điều|Article)\s+\d+\b(?!\.\d)", re.IGNORECASE)


def _legal_heading_level(heading: str) -> int | None:
    stripped = heading.strip()
    if _LEGAL_LVL1_RE.match(stripped):
        return 1
    if _LEGAL_LVL2_RE.match(stripped):
        return 2
    if _LEGAL_LVL3_RE.match(stripped):
        return 3
    return None


def _update_section_hierarchy(active_path: list[str], heading: str) -> list[str]:
    level = _legal_heading_level(heading)
    if level == 1:
        return [heading]
    if level == 2:
        parents = [p for p in active_path if _legal_heading_level(p) == 1]
        return [*parents[:1], heading]
    if level == 3:
        lvl1 = [p for p in active_path if _legal_heading_level(p) == 1][:1]
        lvl2 = [p for p in active_path if _legal_heading_level(p) == 2][:1]
        return [*lvl1, *lvl2, heading]
    return [heading]


def infer_baggage_scope(
    doc: SourceDocumentMetadata,
    section_title: str | None,
    text: str,
) -> BaggageScope:
    """Conservatively infer baggage scope without ever merging cabin & checked-only rules."""
    if doc.scope.baggage_scope in {
        BaggageScope.CABIN,
        BaggageScope.CHECKED,
        BaggageScope.NOT_APPLICABLE,
    }:
        return doc.scope.baggage_scope

    # Only narrow to cabin/checked when the section heading explicitly targets one side.
    heading_lower = (section_title or "").lower()
    heading_cabin = any(h in heading_lower for h in _CABIN_HINTS)
    heading_checked = any(h in heading_lower for h in _CHECKED_HINTS)
    if heading_cabin and not heading_checked:
        return BaggageScope.CABIN
    if heading_checked and not heading_cabin:
        return BaggageScope.CHECKED
    return doc.scope.baggage_scope


_TABLE_SEP_RE = re.compile(r"^[\s|:-]+$")
_TABLE_ITEM_RE = re.compile(r"^\s*(\d+)[.)](?:\s|$)")


def _table_header(lines: list[str], pos: int = 0) -> bool:
    return (
        pos + 1 < len(lines)
        and "|" in lines[pos]
        and "|" in lines[pos + 1]
        and "---" in lines[pos + 1]
        and bool(_TABLE_SEP_RE.fullmatch(lines[pos + 1]))
    )


def _split_oversized_block(block: str, max_chars: int) -> list[str]:
    """Split oversized table/list/paragraph blocks along line boundaries while preserving table headers."""
    if len(block) <= max_chars:
        return [block]

    lines = block.splitlines()
    header_lines: list[str] = []
    body_lines = lines
    if _table_header(lines):
        header_lines = lines[:2]
        body_lines = lines[2:]

    if header_lines:
        # Keep a full-width group label (e.g. a fare condition) with its rows.
        parts = []
        current = list(header_lines)
        group = ""
        group_item = None
        size = sum(len(h) + 1 for h in header_lines)
        for line in body_lines:
            cells = line.split("|")
            group_row = (
                len(cells) >= 3 and cells[0].strip() and not any(c.strip() for c in cells[1:])
            )
            item = _TABLE_ITEM_RE.match(cells[0])
            if group_row:
                group = line
                group_item = item.group(1) if item else None
            elif group_item and item and item.group(1) != group_item:
                # A numbered subheading only covers its own unnumbered continuation rows.
                group = ""
                group_item = None
            if len(current) > 2 and size + len(line) > max_chars:
                parts.append("\n".join(current))
                current = list(header_lines)
                if group and not group_row:
                    current.append(group)
                size = sum(len(h) + 1 for h in current)
            # A single row may exceed the soft target. Keep its conditions intact.
            current.append(line)
            size += len(line) + 1
        if len(current) > 2:
            parts.append("\n".join(current))
        return parts or [block]

    effective_limit = max(300, max_chars)

    parts: list[str] = []
    cur: list[str] = []
    cur_len = 0

    for line in body_lines:
        if len(line) > effective_limit:
            if cur:
                parts.append("\n".join(cur).strip())
                cur = []
                cur_len = 0
            for start in range(0, len(line), effective_limit):
                seg = line[start : start + effective_limit].strip()
                if seg:
                    parts.append(seg)
            continue

        added = len(line) + (1 if cur else 0)
        if cur and (cur_len + added > effective_limit):
            parts.append("\n".join(cur).strip())
            cur = [line]
            cur_len = len(line)
        else:
            cur.append(line)
            cur_len += added

    if cur:
        parts.append("\n".join(cur).strip())

    return [p for p in parts if p]


def _split_blocks_preserving_tables(
    text: str,
    known_headings: set[str] | None = None,
) -> list[str]:
    """Split page text into heading, paragraph, and table blocks without breaking tables."""
    blocks: list[str] = []
    current: list[str] = []
    in_table = False
    headings = known_headings or set()

    lines = text.splitlines()
    for index, line in enumerate(lines):
        stripped = line.strip()
        # Markdown exported from HTML often omits the two outer pipes.
        starts_table = _table_header(lines, index)
        if starts_table:
            in_table = False
        # Only continue unframed rows when their columns match the header.
        is_table_line = (
            starts_table
            or (stripped.startswith("|") and "|" in stripped[1:])
            or (in_table and "|" in stripped
                and stripped.count("|") == current[0].count("|"))
        )
        norm_heading = heading_text(stripped)
        is_heading_line = norm_heading in headings and not is_table_line

        if is_table_line:
            if not in_table and current:
                blocks.append("\n".join(current).strip())
                current = []
            in_table = True
            current.append(line)
        elif is_heading_line:
            if current:
                blocks.append("\n".join(current).strip())
                current = []
            in_table = False
            blocks.append(stripped)
        else:
            if in_table:
                if current:
                    blocks.append("\n".join(current).strip())
                    current = []
                in_table = False
            if not stripped:
                if current:
                    blocks.append("\n".join(current).strip())
                    current = []
            else:
                current.append(line)

    if current:
        blocks.append("\n".join(current).strip())
    return [b for b in blocks if b]


def _deterministic_chunk_id(
    *,
    source_id: str,
    pipeline_version: str,
    page_start: int,
    chunk_index: int,
    section_path: list[str],
    text: str,
) -> str:
    h = hashlib.sha1()
    h.update(f"{source_id}|{pipeline_version}|{page_start}|{'/'.join(section_path)}|{text}".encode("utf-8"))
    return f"{source_id}-p{page_start:02d}-c{chunk_index:03d}-{h.hexdigest()[:8]}"


class HeadingTableChunker:
    """Splits extracted pages into traceable chunks with valid page & section locators."""

    def __init__(self, *, target_chars: int = 1100, min_chunk_chars: int = 120) -> None:
        self.target_chars = target_chars
        self.min_chunk_chars = min_chunk_chars

    def chunk_document(
        self,
        doc: SourceDocumentMetadata,
        pages: list[ExtractedPage],
        *,
        section_starts: dict[int, dict[int, str]] | None = None,
    ) -> list[DocumentChunk]:
        chunks: list[DocumentChunk] = []
        active_section = doc.title
        active_path: list[str] = [doc.title]
        chunk_index = 0

        for page in pages:
            # Reviewed boundaries take precedence over heuristic subheadings, including
            # on continuation pages. Split before buffering or splitting large blocks.
            page_headings = set() if section_starts else {
                heading_text(h) for h in (page.detected_headings or detect_headings(page.text))
            }
            starts = (section_starts or {}).get(page.page_number, {})
            lines = page.text.splitlines()
            cuts = sorted({1, *starts, len(lines) + 1})
            blocks = []
            for begin, stop in zip(cuts, cuts[1:]):
                region = "\n".join(lines[begin - 1 : stop - 1])
                boundary = starts.get(begin)
                for blk in _split_blocks_preserving_tables(region, known_headings=page_headings):
                    # Prefer a list item boundary over cutting through a long clause.
                    parts = [blk]
                    if section_starts and len(blk) > self.target_chars and not blk.startswith("|"):
                        parts = re.split(r"\n(?=[a-z]\.\s+)", blk)
                    for part in parts:
                        for sub in _split_oversized_block(part, int(self.target_chars * 1.4)):
                            blocks.append((sub, boundary))
                            boundary = None

            buffer: list[str] = []
            buffer_len = 0
            buffer_table_idx: int | None = None
            table_counter_on_page = 0

            def _flush(section_name: str, section_hierarchy: list[str], t_idx: int | None) -> None:
                nonlocal chunk_index
                body = "\n\n".join(buffer).strip()
                if not body:
                    return
                prefix = f"[{doc.title} | {section_name}]\n"
                full_text = prefix + body
                cid = _deterministic_chunk_id(
                    source_id=doc.source_id,
                    pipeline_version=PIPELINE_VERSION,
                    page_start=page.page_number,
                    chunk_index=chunk_index,
                    section_path=section_hierarchy,
                    text=full_text,
                )
                has_table = t_idx is not None or any(line.lstrip().startswith("|") for line in body.splitlines())
                chunks.append(
                    DocumentChunk(
                        chunk_id=cid,
                        source_id=doc.source_id,
                        pipeline_version=PIPELINE_VERSION,
                        chunk_index=chunk_index,
                        text=full_text,
                        char_count=len(full_text),
                        has_markdown_table=has_table,
                        locator=ChunkLocator(
                            page_start=page.page_number,
                            page_end=page.page_number,
                            section_path=list(section_hierarchy),
                            section_title=section_name,
                            table_index=t_idx,
                        ),
                        baggage_scope=infer_baggage_scope(doc, section_name, body),
                        carriers=list(doc.scope.carriers),
                        doc_category=doc.doc_category,
                        authority_tier=doc.authority_tier,
                        extraction_method=page.extraction_method,
                        compute_backend=page.compute_backend,
                        ocr_model=page.ocr_model,
                    )
                )
                chunk_index += 1

            for block, boundary in blocks:
                if boundary:
                    if buffer:
                        _flush(active_section, active_path, buffer_table_idx)
                        buffer, buffer_len, buffer_table_idx = [], 0, None
                    active_section, active_path = boundary, [boundary]
                first_line = heading_text(block.splitlines()[0])
                is_heading_block = (
                    first_line in page_headings and len(block.splitlines()) <= 2 and len(first_line) <= 140
                    and not _table_header(block.splitlines())
                )
                is_table_block = block.lstrip().startswith("|") or _table_header(block.splitlines())

                if is_heading_block:
                    legal_level = _legal_heading_level(first_line)
                    flush_threshold = 40 if legal_level is not None else self.min_chunk_chars
                    if (legal_level == 3 and _legal_heading_level(active_section) == 3
                            and any(not part.isdigit() for part in buffer)):
                        flush_threshold = 0
                    if buffer and buffer_len >= flush_threshold:
                        _flush(active_section, active_path, buffer_table_idx)
                        buffer = []
                        buffer_len = 0
                        buffer_table_idx = None
                    active_section = first_line
                    active_path = _update_section_hierarchy(active_path, first_line)
                    buffer.append(block)
                    buffer_len += len(block)
                    continue

                if is_table_block:
                    table_counter_on_page += 1
                    # Preserve page-layout tables from PDF extraction. For HTML keep
                    # the same paragraph budget as the surrounding prose.
                    framed = block.startswith("|") and block.splitlines()[0].rstrip().endswith("|")
                    limit = self.target_chars * 1.4 if framed else self.target_chars
                    if buffer and buffer_len + len(block) > limit and (
                        buffer_len >= self.min_chunk_chars or framed
                    ):
                        _flush(active_section, active_path, buffer_table_idx)
                        buffer = []
                        buffer_len = 0
                    buffer_table_idx = table_counter_on_page
                    buffer.append(block)
                    buffer_len += len(block)
                    continue

                if buffer and (buffer_len + len(block) > self.target_chars) and buffer_len >= self.min_chunk_chars:
                    _flush(active_section, active_path, buffer_table_idx)
                    buffer = []
                    buffer_len = 0
                    buffer_table_idx = None

                buffer.append(block)
                buffer_len += len(block)

            if buffer:
                _flush(active_section, active_path, buffer_table_idx)

        return chunks
