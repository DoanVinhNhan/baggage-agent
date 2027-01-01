import collections
import unicodedata
import re
import json
from base import REPO, read

RAW = REPO / "data/raw/catalog.json"
PROC = REPO / "data/processed"
docs = {x["source_id"]: x for x in read(RAW)["documents"]}
guides = {p.stem: read(p) for p in (PROC / "document_guides").glob("*.json")}
guides = {g["source_id"]: g for g in guides.values()}
chunks = collections.defaultdict(list)
for line in (PROC / "chunks.jsonl").read_text().splitlines():
    c = json.loads(line)
    c["body"] = unicodedata.normalize(
        "NFC", re.sub(r"^\[[^\]]*\]\s*", "", c["text"])
    ).strip()
    chunks[c["source_id"]].append(c)


def validate_corpus():
    assert set(docs) == set(guides) == set(chunks)
    for doc, rows in chunks.items():
        g = guides[doc]
        assert (
            g["source_sha256"] == docs[doc]["sha256"] and g["summary"] and g["outline"]
        )
        ids = {c["chunk_id"] for c in rows}
        assert all(
            h[k] in ids
            for h in g["outline"]
            for k in ("first_chunk_id", "last_chunk_id")
        )


validate_corpus()
