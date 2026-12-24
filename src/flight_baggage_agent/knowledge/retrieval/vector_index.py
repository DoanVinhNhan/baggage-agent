"""Zero-GPU NumPy reader for dense embeddings computed on Google Colab Pro."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence

import numpy as np


class VectorIndex:
    """Lightweight cosine-similarity lookup over ``embeddings_v0.npz`` (no torch needed)."""

    def __init__(
        self,
        *,
        chunk_ids: list[str],
        vectors: np.ndarray,
        manifest: dict | None = None,
    ) -> None:
        self.chunk_ids = chunk_ids
        self.manifest = manifest or {}
        if len(chunk_ids) == 0:
            self._matrix = np.zeros((0, 0), dtype=np.float32)
        else:
            mat = np.asarray(vectors, dtype=np.float32)
            norms = np.linalg.norm(mat, axis=1, keepdims=True)
            norms = np.where(norms == 0.0, 1.0, norms)
            self._matrix = mat / norms
        self._id_to_pos = {cid: idx for idx, cid in enumerate(chunk_ids)}

    @property
    def is_available(self) -> bool:
        return len(self.chunk_ids) > 0 and self._matrix.size > 0

    @property
    def dimension(self) -> int:
        if not self.is_available:
            return 0
        return int(self._matrix.shape[1])

    @property
    def model_name(self) -> str | None:
        name = self.manifest.get("model_name")
        return str(name) if name else None

    @classmethod
    def empty(cls) -> VectorIndex:
        return cls(chunk_ids=[], vectors=np.zeros((0, 0), dtype=np.float32), manifest={})

    @classmethod
    def load(cls, npz_path: Path, manifest_path: Path | None = None) -> VectorIndex:
        if not npz_path.is_file():
            return cls.empty()
        data = np.load(npz_path, allow_pickle=False)
        chunk_ids = [str(x) for x in data["chunk_ids"].tolist()]
        vectors = data["vectors"]
        manifest: dict = {}
        if manifest_path is not None and manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        return cls(chunk_ids=chunk_ids, vectors=vectors, manifest=manifest)

    def vector_for(self, key: str) -> list[float] | None:
        pos = self._id_to_pos.get(key)
        return self._matrix[pos].tolist() if pos is not None else None

    def score_candidates(
        self,
        query_vector: Sequence[float] | np.ndarray,
        *,
        allowed_chunk_ids: set[str] | None = None,
    ) -> dict[str, float]:
        if not self.is_available:
            return {}
        q = np.asarray(query_vector, dtype=np.float32)
        q_norm = float(np.linalg.norm(q))
        if q_norm == 0.0:
            return {}
        q = q / q_norm
        if q.shape[0] != self._matrix.shape[1]:
            raise ValueError(
                f"Query vector dim {q.shape[0]} != index dim {self._matrix.shape[1]}"
            )

        if allowed_chunk_ids is None:
            sims = self._matrix @ q
            return {self.chunk_ids[i]: float(sims[i]) for i in range(len(self.chunk_ids))}

        positions = [self._id_to_pos[cid] for cid in allowed_chunk_ids if cid in self._id_to_pos]
        if not positions:
            return {}
        sub = self._matrix[positions]
        sims = sub @ q
        return {self.chunk_ids[pos]: float(sims[idx]) for idx, pos in enumerate(positions)}
