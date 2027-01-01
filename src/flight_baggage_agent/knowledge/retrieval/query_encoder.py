"""Runtime query encoder and batch document embedder for $0 Gemini Embedding Free Tier.

Design invariants:
1. API key is ALWAYS passed via the ``x-goog-api-key`` HTTP header (never in URL query params)
   and is never logged.
2. Runtime ``GeminiQueryEncoder`` uses a bounded LRU cache in RAM (default 256 queries)
   and safely returns ``None`` on missing key, HTTP 429, or network failure so
   ``KnowledgeRetriever`` seamlessly falls back to BM25 + Ontology.
3. Batch corpus embedding respects ``PrivacyGuard`` (only ``public`` and
   ``public_guidance_only`` documents are sent to Free Tier) and stays under
   Free Tier limits (<= 24,000 TPM and <= 80 RPM).
"""

from __future__ import annotations

import math
import os
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Literal, Protocol, runtime_checkable

import httpx

from flight_baggage_agent.knowledge.ingestion.opencode_ocr import PrivacyGuard
from flight_baggage_agent.knowledge.metadata.schema import (
    DocumentChunk,
    SourceDocumentMetadata,
)
from flight_baggage_agent.knowledge.ontology.normalizer_vi import normalize_vietnamese_text

GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"
DEFAULT_GEMINI_DIM = 768
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"

HttpPostFn = Callable[[str, dict[str, str], dict[str, Any], float], httpx.Response]


def _default_http_post(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: float,
) -> httpx.Response:
    return httpx.post(url, headers=headers, json=payload, timeout=timeout)


def _l2_normalize(values: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in values))
    if norm == 0.0:
        return values
    return [v / norm for v in values]


@runtime_checkable
class QueryEncoder(Protocol):
    """Lightweight runtime encoder interface decoupled from specific providers."""

    model_name: str
    dimension: int

    def encode_query(self, text: str) -> list[float] | None:
        """Encode a single query into an L2-normalized vector, or None to fall back to BM25."""
        ...


class GeminiQueryEncoder:
    """Zero-cost runtime query encoder using Google AI Studio ``gemini-embedding-001``."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model_name: str = GEMINI_EMBEDDING_MODEL,
        dimension: int = DEFAULT_GEMINI_DIM,
        api_base: str = GEMINI_API_BASE,
        timeout_seconds: float = 5.0,
        cache_size: int = 256,
        http_post: HttpPostFn | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY")
        self.model_name = model_name
        self.dimension = dimension
        self.api_base = api_base.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.requests_sent = 0
        self.cache_size = max(0, cache_size)
        self._http_post = http_post or _default_http_post
        self._cache: OrderedDict[str, list[float]] = OrderedDict()

    def _cache_get(self, key: str) -> list[float] | None:
        vec = self._cache.get(key)
        if vec is not None:
            self._cache.move_to_end(key)
        return vec

    def _cache_put(self, key: str, vec: list[float]) -> None:
        if self.cache_size <= 0:
            return
        self._cache[key] = vec
        self._cache.move_to_end(key)
        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)

    def encode_query(self, text: str) -> list[float] | None:
        if not self.api_key or not text.strip():
            return None

        cache_key = normalize_vietnamese_text(text).normalized
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        url = f"{self.api_base}/models/{self.model_name}:embedContent"
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": f"models/{self.model_name}",
            "content": {"parts": [{"text": text}]},
            "taskType": "RETRIEVAL_QUERY",
            "outputDimensionality": self.dimension,
        }

        try:
            self.requests_sent += 1
            resp = self._http_post(url, headers, payload, self.timeout_seconds)
            if resp.status_code != 200:
                return None
            data = resp.json()
            values = (data.get("embedding") or {}).get("values")
            if not isinstance(values, list) or len(values) != self.dimension:
                return None
            normalized = _l2_normalize([float(v) for v in values])
            self._cache_put(cache_key, normalized)
            return normalized
        except Exception:
            return None


@dataclass(frozen=True)
class BatchEmbedStats:
    eligible_items: int
    skipped_private_items: int
    estimated_tokens: int
    requests_sent: int


class GeminiBatchEmbedder:
    """Rate-limited batch embedder respecting Free Tier quotas (<=24k TPM, <=80 RPM) & PrivacyGuard."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model_name: str = GEMINI_EMBEDDING_MODEL,
        dimension: int = DEFAULT_GEMINI_DIM,
        api_base: str = GEMINI_API_BASE,
        max_tpm: int = 24000,
        max_rpm: int = 80,
        max_batch_size: int = 32,
        timeout_seconds: float = 30.0,
        http_post: HttpPostFn | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY")
        self.model_name = model_name
        self.dimension = dimension
        self.api_base = api_base.rstrip("/")
        self.max_tpm = max_tpm
        self.max_rpm = max_rpm
        self.max_batch_size = max(1, max_batch_size)
        self.timeout_seconds = timeout_seconds
        self._http_post = http_post or _default_http_post
        self._sleep = sleep_fn

    @staticmethod
    def estimate_tokens(text: str) -> int:
        # Vietnamese + English text averages ~3 chars per token conservatively.
        return max(1, len(text) // 3)

    @classmethod
    def filter_public_chunks(
        cls,
        chunks: list[DocumentChunk],
        docs_by_id: dict[str, SourceDocumentMetadata],
    ) -> tuple[list[DocumentChunk], list[str]]:
        """Keep only chunks whose source document allows Free Tier cloud processing."""
        allowed: list[DocumentChunk] = []
        skipped_sources: set[str] = set()
        for chunk in chunks:
            doc = docs_by_id.get(chunk.source_id)
            if doc is not None and PrivacyGuard.is_allowed_for_free_cloud_ocr(doc):
                allowed.append(chunk)
            else:
                skipped_sources.add(chunk.source_id)
        return allowed, sorted(skipped_sources)

    def _plan_batches(self, texts: list[str]) -> list[list[tuple[int, str]]]:
        batches: list[list[tuple[int, str]]] = []
        current: list[tuple[int, str]] = []
        current_tokens = 0
        token_cap = min(self.max_tpm, 12000)  # Keep each single request safely below TPM ceiling.

        for idx, text in enumerate(texts):
            tok = self.estimate_tokens(text)
            if current and (
                len(current) >= self.max_batch_size or current_tokens + tok > token_cap
            ):
                batches.append(current)
                current = []
                current_tokens = 0
            current.append((idx, text))
            current_tokens += tok

        if current:
            batches.append(current)
        return batches

    def plan_dry_run(self, texts: list[str], skipped_count: int = 0) -> BatchEmbedStats:
        batches = self._plan_batches(texts)
        est_tokens = sum(self.estimate_tokens(t) for t in texts)
        return BatchEmbedStats(
            eligible_items=len(texts),
            skipped_private_items=skipped_count,
            estimated_tokens=est_tokens,
            requests_sent=len(batches),
        )

    def embed_texts(
        self,
        texts: list[str],
        *,
        task_type: Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"] = "RETRIEVAL_DOCUMENT",
    ) -> tuple[list[list[float]], int]:
        if not self.api_key:
            raise RuntimeError("Thiếu GEMINI_API_KEY để gọi Gemini batchEmbedContents.")
        if not texts:
            return [], 0

        batches = self._plan_batches(texts)
        vectors: list[list[float]] = [[] for _ in texts]
        url = f"{self.api_base}/models/{self.model_name}:batchEmbedContents"
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
        }

        min_interval = 60.0 / max(self.max_rpm, 1)
        tokens_in_window = 0
        window_start = time.monotonic()

        for batch_idx, batch in enumerate(batches):
            batch_tokens = sum(self.estimate_tokens(t) for _, t in batch)
            elapsed = time.monotonic() - window_start
            if tokens_in_window + batch_tokens > self.max_tpm and elapsed < 60.0:
                self._sleep(60.0 - elapsed + 0.5)
                window_start = time.monotonic()
                tokens_in_window = 0
            elif batch_idx > 0:
                self._sleep(min_interval)

            requests_body = [
                {
                    "model": f"models/{self.model_name}",
                    "content": {"parts": [{"text": txt}]},
                    "taskType": task_type,
                    "outputDimensionality": self.dimension,
                }
                for _, txt in batch
            ]

            resp: httpx.Response | None = None
            for attempt in range(3):
                resp = self._http_post(url, headers, {"requests": requests_body}, self.timeout_seconds)
                if resp.status_code == 429:
                    self._sleep(float(2 ** (attempt + 1)))
                    continue
                if resp.status_code >= 400:
                    if getattr(resp, "request", None) is not None:
                        resp.raise_for_status()
                    raise RuntimeError(f"Gemini batchEmbedContents HTTP {resp.status_code}")
                break
            else:
                assert resp is not None
                if getattr(resp, "request", None) is not None:
                    resp.raise_for_status()
                raise RuntimeError(f"Gemini batchEmbedContents HTTP {resp.status_code} after retries")

            assert resp is not None
            data = resp.json()
            embeddings = data.get("embeddings") or []
            if len(embeddings) != len(batch):
                raise RuntimeError(
                    f"Số vector trả về ({len(embeddings)}) không khớp batch ({len(batch)})."
                )
            for (orig_idx, _), emb in zip(batch, embeddings):
                vals = emb.get("values") or []
                vectors[orig_idx] = _l2_normalize([float(v) for v in vals])

            tokens_in_window += batch_tokens

        return vectors, len(batches)
