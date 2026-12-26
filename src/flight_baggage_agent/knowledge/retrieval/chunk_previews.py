"""Short navigation hints. Only the original chunks can serve as evidence."""

import hashlib
import json
import re
import unicodedata
from pathlib import Path

from ..metadata.schema import DocumentChunk

VERSION = "1.0.0"
FILENAME = "chunk_previews.json"


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def fingerprint(chunk: DocumentChunk) -> str:
    return digest(chunk.text)


def clean_summary(value: str) -> str:
    text = " ".join(unicodedata.normalize("NFC", value).split())
    if not text or text.endswith(("...", "…")) or text[-1] not in ".!?":
        raise ValueError("Tóm tắt trống hoặc bị cắt.")
    # Reject untranslated replies without penalizing foreign names in Vietnamese text.
    if not re.search(r"[àáảãạăâèéẻẽẹêìíỉĩịòóỏõọôơùúủũụưỳýỷỹỵđạ-ỹ]", text, re.I):
        raise ValueError("Không thấy dấu hiệu văn bản tiếng Việt.")
    if len(re.split(r"(?<=[.!?])\s+", text)) > 2:
        raise ValueError("Tóm tắt dài hơn hai câu.")
    return text


def load_previews(path: Path, chunks: list[DocumentChunk]) -> dict[str, str]:
    return load_summaries(path, ((c.chunk_id, c.text) for c in chunks))


SECTION_FILENAME = "section_summaries.json"


def load_sections(path, nav):
    return load_summaries(path, (
        (e.key, nav.section_input(e)) for e in nav.sections.values() if e.start != e.end
    ))


def load_summaries(path, inputs) -> dict[str, str]:
    if not path.exists():
        return {}
    data = json.loads(path.read_bytes())
    if data.get("version") != VERSION:
        raise ValueError(f"Phiên bản không tương thích: {path.name}")
    rows = data["items"]
    result = {}
    for key, text in inputs:
        row = rows.get(key)
        if not isinstance(row, dict) or row.get("sha256") != digest(text):
            continue
        try:
            result[key] = clean_summary(row["summary"])
        except (KeyError, TypeError, ValueError):
            continue
    return result
