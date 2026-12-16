"""Deterministic heading-aware & table-aware chunker preserving strict locators."""

from __future__ import annotations

import hashlib
import re

from flight_baggage_agent.knowledge.ingestion.pdf_extractor import ExtractedPage, detect_headings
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
_LEGAL_LVL3_RE = re.compile(r"^Điều\s+\d+\b", re.IGNORECASE)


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


def _split_oversized_block(block: str, max_chars: int) -> list[str]:
    """Split oversized table/list/paragraph blocks along line boundaries while preserving table headers."""
    if len(block) <= max_chars:
        return [block]

    lines = block.splitlines()
    header_lines: list[str] = []
    body_lines = lines
    if (
        len(lines) >= 2
        and "|" in lines[0]
        and "|" in lines[1]
        and "---" in lines[1]
        and _TABLE_SEP_RE.match(lines[1].strip())
    ):
        header_lines = lines[:2]
        body_lines = lines[2:]

    header_len = sum(len(h) + 1 for h in header_lines)
    effective_limit = max(300, max_chars - header_len)

    parts: list[str] = []
    cur: list[str] = []
    cur_len = 0

    for line in body_lines:
        if len(line) > effective_limit:
            if cur:
                parts.append("\n".join([*header_lines, *cur]).strip())
                cur = []
                cur_len = 0
            for start in range(0, len(line), effective_limit):
                seg = line[start : start + effective_limit].strip()
                if seg:
                    parts.append("\n".join([*header_lines, seg]).strip())
            continue

        added = len(line) + (1 if cur else 0)
        if cur and (cur_len + added > effective_limit):
            parts.append("\n".join([*header_lines, *cur]).strip())
            cur = [line]
            cur_len = len(line)
        else:
            cur.append(line)
            cur_len += added

    if cur:
        parts.append("\n".join([*header_lines, *cur]).strip())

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

    for line in text.splitlines():
        stripped = line.strip()
        is_table_line = stripped.startswith("|") and "|" in stripped[1:]
        norm_heading = re.sub(r"[*_`]+", "", re.sub(r"\s+", " ", stripped).lstrip("# ")).strip()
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
    ) -> list[DocumentChunk]:
        chunks: list[DocumentChunk] = []
        active_section = doc.title
        active_path: list[str] = [doc.title]
        chunk_index = 0

        for page in pages:
            page_headings = set(page.detected_headings or detect_headings(page.text))
            raw_blocks = _split_blocks_preserving_tables(page.text, known_headings=page_headings)
            max_block_chars = int(self.target_chars * 1.4)
            blocks = [
                sub
                for blk in raw_blocks
                for sub in _split_oversized_block(blk, max_block_chars)
            ]
            if not blocks:
                continue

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
                has_table = any(line.lstrip().startswith("|") for line in body.splitlines())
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

            for block in blocks:
                first_line = re.sub(r"[*_`]+", "", re.sub(r"\s+", " ", block.splitlines()[0]).strip().lstrip("# ")).strip()
                is_heading_block = (
                    first_line in page_headings and len(block.splitlines()) <= 2 and len(first_line) <= 140
                )
                is_table_block = block.lstrip().startswith("|")

                if is_heading_block:
                    legal_level = _legal_heading_level(first_line)
                    flush_threshold = 40 if legal_level is not None else self.min_chunk_chars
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
                    if buffer and (buffer_len + len(block) > self.target_chars * 1.4):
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
