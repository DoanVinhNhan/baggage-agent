"""Navigation units point to ranges of original chunks, never synthetic evidence."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from ..metadata.schema import (
    AuthorityTier,
    DocCategory,
    DocumentChunk,
    SourceDocumentMetadata,
    UsageRights,
)

LEVELS = ("document", "section", "chunk")


def public_document(doc: SourceDocumentMetadata) -> bool:
    return (
        doc.usage_rights in (UsageRights.PUBLIC, UsageRights.PUBLIC_GUIDANCE_ONLY)
        and doc.doc_category
        not in (DocCategory.PROJECT_SPECIFICATION, DocCategory.TECHNICAL_INTEGRATION)
        and doc.authority_tier != AuthorityTier.INTERNAL_TECHNICAL
    )


def has_passage(chunk: DocumentChunk) -> bool:
    """Exclude heading-only pages and link directories from citable text."""
    first, sep, rest = chunk.text.partition("\n")
    body = rest if sep and first.startswith("[") and first.endswith("]") else chunk.text
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if not lines or all(line.startswith("#") for line in lines):
        return False
    if lines[0].startswith("#") and lines[0].lstrip("# ").casefold() in {
        "thông tin liên quan",
        "thông tin tham khảo khác",
        "related information",
        "related links",
        "useful links",
        "further reading",
        "see also",
    }:
        return not any(line.startswith(("* ", "- ")) for line in lines[1:])
    return True


def chunk_digest(chunks):
    digest = hashlib.sha256()
    for c in chunks:
        digest.update(
            json.dumps(
                [c.chunk_id, c.locator.page_start, c.locator.page_end, c.text], ensure_ascii=False
            ).encode()
        )
    return digest.hexdigest()


@dataclass(frozen=True)
class Entry:
    key: str
    source_id: str
    start: int
    end: int
    text: str
    title: str


class Navigation:
    def __init__(
        self,
        docs: dict[str, SourceDocumentMetadata],
        chunks: list[DocumentChunk],
        folder: Path | None = None,
    ):
        self.by_source = defaultdict(list)
        self.entries = {level: {} for level in LEVELS}
        self.summaries = {}
        self.chunk_summaries: dict[str, str] = {}
        self.section_summaries: dict[str, str] = {}
        # Reading also covers introductory material outside the indexed outline.
        self.sections: dict[str, Entry] = {}
        self.by_document: dict[str, list[Entry]] = defaultdict(list)
        self.reading_section: dict[str, str] = {}
        self.section_for = {}
        self.citable = set()
        for c in chunks:
            self.by_source[c.source_id].append(c)
            if has_passage(c):
                self.citable.add(c.chunk_id)
            self.entries["chunk"][c.chunk_id] = Entry(
                c.chunk_id, c.source_id, c.chunk_index, c.chunk_index, c.text, ""
            )
        if not folder or not folder.is_dir():
            return
        for sid, group in self.by_source.items():
            doc = docs.get(sid)
            if not doc or not public_document(doc):
                continue
            path = folder / f"{sid}.json"
            if not path.is_file():
                continue
            group.sort(key=lambda c: c.chunk_index)
            guide = json.loads(path.read_bytes())
            if (
                guide["source_id"] != sid
                or guide["source_sha256"] != doc.sha256
                or guide["chunks_sha256"] != chunk_digest(group)
                or any(i != c.chunk_index for i, c in enumerate(group))
            ):
                raise ValueError(f"Mục lục không khớp nguồn {sid}. Chạy build_document_guides.py.")
            self._add(doc, group, guide)
            start = guide["outline"][0]["chunk_start"]
            if start:
                self._register(Entry(f"{sid}-intro", sid, 0, start - 1, "", "Phần mở đầu"))
            for item in guide["outline"]:
                self._register(self.entries["section"][item["section_id"]])

    def _register(self, entry):
        self.sections[entry.key] = entry
        self.by_document[entry.source_id].append(entry)
        for c in self.group(entry):
            self.reading_section[c.chunk_id] = entry.key

    def section_summary(self, entry):
        if entry.start == entry.end:
            chunk = self.by_source[entry.source_id][entry.start]
            return self.chunk_summaries.get(chunk.chunk_id, "")
        return self.section_summaries.get(entry.key, "")

    def section_input(self, entry):
        title = self.entries["document"][entry.source_id].title
        body = "\n\n".join(c.text for c in self.group(entry))
        return f"Tài liệu: {title}\nĐề mục: {entry.title}\n\n{body}"

    def _add(self, doc, chunks, guide):
        sid = doc.source_id
        scope = doc.scope
        metadata = " · ".join(
            filter(
                None,
                [
                    doc.title,
                    doc.publisher,
                    doc.version,
                    *scope.countries,
                    *scope.carriers,
                    *scope.airports,
                ],
            )
        )
        summary = guide["summary"].strip()
        if not summary or not guide["outline"]:
            raise ValueError(f"Thiếu tóm tắt hoặc mục lục {sid}.")
        self.summaries[sid] = summary
        self.entries["document"][sid] = Entry(
            sid, sid, 0, len(chunks) - 1, f"{metadata}\n{summary}", doc.title
        )
        previous = -1
        for section in guide["outline"]:
            key = section["section_id"]
            start, end = section["chunk_start"], section["chunk_end"]
            if (
                not previous < start <= end < len(chunks)
                or key in self.entries["section"]
                or (previous != -1 and start != previous + 1)
                or chunks[start].chunk_id != section["first_chunk_id"]
                or chunks[end].chunk_id != section["last_chunk_id"]
                or chunks[start].locator.page_start != section["page_start"]
                or chunks[end].locator.page_end != section["page_end"]
            ):
                raise ValueError(f"Đề mục không khớp nguồn {sid}.")
            previous = end
            title = section["title"]
            text = f"{title}\n{section['anchor']}\n{metadata}"
            self.entries["section"][key] = Entry(key, sid, start, end, text, title)
            for chunk in chunks[start : end + 1]:
                self.section_for[chunk.chunk_id] = key
        if previous != len(chunks) - 1:
            raise ValueError(f"Mục lục thiếu đoạn cuối của {sid}.")

    def texts(self, level):
        return [(key, entry.text) for key, entry in self.entries[level].items()]

    def group(self, entry):
        return self.by_source[entry.source_id][entry.start : entry.end + 1]
