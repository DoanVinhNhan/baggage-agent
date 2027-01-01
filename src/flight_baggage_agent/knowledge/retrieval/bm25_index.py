"""Pure-Python bilingual BM25 index serializable to JSON."""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from flight_baggage_agent.knowledge.metadata.schema import DocumentChunk
from flight_baggage_agent.knowledge.ontology.normalizer_vi import tokenize_bilingual

BM25_INDEX_VERSION = "0.1.0"


def entry_hash(key, text):
    return hashlib.sha256((key + "\0" + text).encode()).digest()


def content_hash(items):
    return hashlib.sha256(b"".join(entry_hash(k, text) for k, text in items)).hexdigest()


class BM25Index:
    """BM25 lexical retriever supporting accented and accent-folded Vietnamese tokens."""

    def __init__(
        self,
        *,
        chunk_ids: list[str],
        doc_freqs: dict[str, int],
        term_freqs: list[dict[str, int]],
        doc_lengths: list[int],
        chunks_sha256: str,
        k1: float = 1.5,
        b: float = 0.75,
    ) -> None:
        self.chunk_ids = chunk_ids
        self.doc_freqs = doc_freqs
        self.term_freqs = term_freqs
        self.doc_lengths = doc_lengths
        self.chunks_sha256 = chunks_sha256
        self.k1 = k1
        self.b = b
        self.num_docs = len(chunk_ids)
        self.avg_dl = (sum(doc_lengths) / self.num_docs) if self.num_docs else 1.0
        self._id_to_pos = {cid: idx for idx, cid in enumerate(chunk_ids)}

    @classmethod
    def build(cls, chunks: list[DocumentChunk]) -> BM25Index:
        return cls.build_texts((c.chunk_id, c.text) for c in chunks)

    @classmethod
    def build_texts(cls, items: Iterable[tuple[str, str]]) -> BM25Index:
        chunk_ids: list[str] = []
        doc_freqs: Counter[str] = Counter()
        term_freqs: list[dict[str, int]] = []
        doc_lengths: list[int] = []
        digest = hashlib.sha256()

        for key, text in items:
            digest.update(entry_hash(key, text))
            tokens = tokenize_bilingual(text)
            tf = Counter(tokens)
            chunk_ids.append(key)
            term_freqs.append(dict(tf))
            doc_lengths.append(len(tokens))
            for term in tf:
                doc_freqs[term] += 1

        return cls(
            chunk_ids=chunk_ids,
            doc_freqs=dict(doc_freqs),
            term_freqs=term_freqs,
            doc_lengths=doc_lengths,
            chunks_sha256=digest.hexdigest(),
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "index_version": BM25_INDEX_VERSION,
            "chunks_sha256": self.chunks_sha256,
            "k1": self.k1,
            "b": self.b,
            "chunk_ids": self.chunk_ids,
            "doc_freqs": self.doc_freqs,
            "term_freqs": self.term_freqs,
            "doc_lengths": self.doc_lengths,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> BM25Index:
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            chunk_ids=data["chunk_ids"],
            doc_freqs=data["doc_freqs"],
            term_freqs=data["term_freqs"],
            doc_lengths=data["doc_lengths"],
            chunks_sha256=data["chunks_sha256"],
            k1=float(data.get("k1", 1.5)),
            b=float(data.get("b", 0.75)),
        )

    def query_weight(self, query_text: str, extra_terms: list[str]) -> float:
        """Reference BM25 score at average length and one occurrence per query token."""
        tokens = tokenize_bilingual(" ".join((query_text, *extra_terms)))
        return sum(
            math.log((self.num_docs + 1) / (self.doc_freqs.get(token, 0) + 0.5))
            for token in tokens
        )

    def score_candidates(
        self,
        query_text: str,
        *,
        allowed_chunk_ids: set[str] | None = None,
        extra_terms: list[str] | None = None,
    ) -> dict[str, float]:
        """Compute BM25 scores for candidate chunks matching query + ontology terms."""
        if self.num_docs == 0:
            return {}
        combined_query = query_text
        if extra_terms:
            combined_query = f"{query_text} {' '.join(extra_terms)}"
        query_tokens = tokenize_bilingual(combined_query)
        if not query_tokens:
            return {}

        positions = (
            [self._id_to_pos[cid] for cid in allowed_chunk_ids if cid in self._id_to_pos]
            if allowed_chunk_ids is not None
            else list(range(self.num_docs))
        )

        scores: dict[str, float] = {}
        for pos in positions:
            tf_map = self.term_freqs[pos]
            dl = self.doc_lengths[pos]
            total = 0.0
            for qtok in query_tokens:
                tf = tf_map.get(qtok, 0)
                if tf == 0:
                    continue
                df = self.doc_freqs.get(qtok, 0)
                idf = math.log(1.0 + (self.num_docs - df + 0.5) / (df + 0.5))
                denom = tf + self.k1 * (1.0 - self.b + self.b * (dl / self.avg_dl))
                total += idf * ((tf * (self.k1 + 1.0)) / max(denom, 1e-9))
            if total > 0.0:
                scores[self.chunk_ids[pos]] = total
        return scores
