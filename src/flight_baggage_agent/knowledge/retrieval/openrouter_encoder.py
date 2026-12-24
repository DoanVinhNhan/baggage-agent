"""The same OpenRouter embedding model for corpus and query vectors."""

from __future__ import annotations

import os
from functools import lru_cache

import httpx
import numpy as np

from .query_encoder import _default_http_post

URL = "https://openrouter.ai/api/v1/embeddings"


class OpenRouterEncoder:
    model_name = "baai/bge-m3"
    dimension = 1024

    def __init__(self, *, api_key=None, http_post=None):
        self.api_key = os.environ.get("OPENROUTER_API_KEY") if api_key is None else api_key
        self._post = http_post or _default_http_post
        self.requests_sent = 0
        self.cost = 0.0
        self.tokens = 0
        self._cached = lru_cache(maxsize=256)(self._one)

    def encode_batch(self, texts: list[str], timeout=60.0):
        if not self.api_key:
            raise ValueError("Thiếu OPENROUTER_API_KEY.")
        self.requests_sent += 1
        response = self._post(
            URL,
            {"Authorization": "Bearer " + self.api_key},
            {"model": self.model_name, "input": texts, "encoding_format": "float"},
            timeout,
        )
        if response.status_code != 200:
            raise ValueError(f"OpenRouter embedding HTTP {response.status_code}.")
        payload = response.json()
        usage = payload.get("usage") or {}
        self.cost += float(usage.get("cost") or 0)
        self.tokens += int(usage.get("prompt_tokens") or 0)
        name = str(payload.get("model", self.model_name)).lower().strip()
        if name not in {self.model_name, "bge-m3", "parasail-bge-m3"}:
            raise ValueError("OpenRouter trả về sai model embedding.")

        rows = sorted(payload.get("data", []), key=lambda item: item["index"])
        if [row["index"] for row in rows] != list(range(len(texts))):
            raise ValueError("Thiếu hoặc trùng vector embedding.")
        matrix = np.asarray([r["embedding"] for r in rows], dtype=np.float32)
        if matrix.shape != (len(texts), self.dimension) or not np.isfinite(matrix).all():
            raise ValueError("Vector embedding không hợp lệ.")
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        if not np.all(np.isfinite(norms) & (norms > 0)):
            raise ValueError("Vector embedding rỗng.")
        return matrix / norms

    def _one(self, text):
        return self.encode_batch([text], timeout=12.0)[0].tolist()

    def encode_query(self, text: str) -> list[float] | None:
        if not self.api_key or not text.strip():
            return None
        try:
            return self._cached(text.strip())
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return None
