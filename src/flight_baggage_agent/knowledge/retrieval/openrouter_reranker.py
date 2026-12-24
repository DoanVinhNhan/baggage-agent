"""Optional second pass over already eligible, public passages."""

import math
import os
from dataclasses import dataclass

import httpx

from .query_encoder import _default_http_post

URL = "https://openrouter.ai/api/v1/rerank"
DEFAULT_MODEL = "cohere/rerank-5-fast"


@dataclass(frozen=True)
class Ranking:
    scores: dict[int, float]
    cost_usd: float | None = None
    error: str | None = None


class OpenRouterReranker:
    def __init__(self, *, api_key, model=DEFAULT_MODEL, candidates=20, http_post=None):
        if not api_key or not api_key.strip():
            raise ValueError("Thiếu OPENROUTER_API_KEY để xếp hạng lại.")
        if not all(33 <= ord(c) <= 126 for c in api_key.strip()):
            raise ValueError("OPENROUTER_API_KEY không hợp lệ.")
        if not 1 <= candidates <= 50:
            raise ValueError("RERANK_CANDIDATES phải từ 1 đến 50.")
        self._key = api_key.strip()
        self.model = model
        self.candidates = candidates
        self._post = http_post or _default_http_post

    @classmethod
    def from_env(cls):
        enabled = os.getenv("RERANK_ENABLED", "").strip().lower()
        if enabled in ("", "false", "0", "no"):
            return None
        if enabled not in ("true", "1", "yes"):
            raise ValueError("RERANK_ENABLED phải là true hoặc false.")
        try:
            count = int(os.getenv("RERANK_CANDIDATES", "20"))
        except ValueError:
            raise ValueError("RERANK_CANDIDATES phải là số nguyên.") from None
        return cls(
            api_key=os.getenv("OPENROUTER_API_KEY"),
            model=os.getenv("RERANK_MODEL", "").strip() or DEFAULT_MODEL,
            candidates=count,
        )

    def rank(self, question: str, documents: list[str]) -> Ranking:
        # Request the whole shortlist. Never mix provider scores with retrieval scores.
        payload = {
            "model": self.model, "query": question, "documents": documents,
            "top_n": len(documents),
        }
        cost = None
        try:
            response = self._post(
                URL, {"Authorization": "Bearer " + self._key}, payload, 12.0
            )
            if response.status_code != 200:
                return Ranking({}, error=f"http_{response.status_code}")
            data = response.json()
            value = (data.get("usage") or {}).get("cost")
            if type(value) in (float, int) and math.isfinite(value) and value >= 0:
                cost = value
            scores = {}
            for row in data["results"]:
                index, score = row["index"], row["relevance_score"]
                if (
                    type(index) is not int or index in scores or not 0 <= index < len(documents)
                    or type(score) not in (float, int) or not math.isfinite(score)
                ):
                    raise ValueError
                scores[index] = float(score)
            if len(scores) != len(documents):
                raise ValueError
            return Ranking(scores, cost)
        except httpx.HTTPError:
            return Ranking({}, error="network")
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            return Ranking({}, cost, "invalid_response")
