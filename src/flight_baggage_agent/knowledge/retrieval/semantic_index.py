"""Search-only indexes. No source text or synthetic questions become evidence."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .bm25_index import BM25Index
from .openrouter_encoder import OpenRouterEncoder
from .vector_index import VectorIndex


@dataclass(frozen=True)
class Node:
    key: str
    path: tuple[str, ...]
    labels: tuple[str, ...]
    names: tuple[str, ...]


@dataclass(frozen=True)
class Vocabulary:
    nodes: dict[str, Node]
    questions: dict[str, str]
    owners: dict[str, str]

    @classmethod
    def read(cls, directory: Path, *, questions: bool = True):
        raw = (directory / "ontology_v1.json").read_bytes()
        data = json.loads(raw)
        rows = data["nodes"] + data["concepts"]
        indexed = {row["id"]: row for row in rows}
        if len(rows) != len(indexed):
            raise ValueError("Trùng mã nút Ontology.")
        nodes = {}
        for key, item in indexed.items():
            path = [key]
            while parent := indexed[path[0]]["parent_id"]:
                if parent not in indexed or parent in path or len(path) >= 4:
                    raise ValueError(f"Sai đường dẫn Ontology tại {key}.")
                path.insert(0, parent)
            labels = tuple(indexed[k]["name_vi"] for k in path)
            names = (item["name_vi"], item.get("name_en"), *item.get("aliases", []))
            nodes[key] = Node(key, tuple(path), labels, tuple(dict.fromkeys(filter(None, names))))
        texts, owners = {}, {}
        if questions:
            d2q = json.loads((directory / "doc2query_v1.json").read_bytes())
            if d2q["ontology_sha256"] != hashlib.sha256(raw).hexdigest():
                raise ValueError("Doc2Query và Ontology khác phiên bản.")
            for record in d2q["nodes"]:
                key = record["node_id"]
                if key not in nodes or record["path"] != list(nodes[key].path):
                    raise ValueError(f"Sai đường dẫn Doc2Query tại {key}.")
                for q in record["questions"]:
                    qid = q["question_id"]
                    if qid in owners or qid in nodes or not q["text"].strip():
                        raise ValueError(f"Câu Doc2Query không hợp lệ tại {key}.")
                    texts[qid], owners[qid] = q["text"], key
            if set(owners.values()) != set(nodes):
                raise ValueError("Doc2Query chưa bao phủ đủ nút.")
        return cls(nodes, texts, owners)

    def ontology_items(self):
        for key, node in self.nodes.items():
            yield key, " · ".join((" > ".join(node.labels), *node.names[1:]))

    def items(self):
        yield from self.ontology_items()
        yield from self.questions.items()


class SemanticIndex:
    def __init__(self, vocabulary: Vocabulary, vectors: VectorIndex | None = None):
        self.vocab = vocabulary
        self.bm25 = BM25Index.build_texts(vocabulary.ontology_items())
        self.vectors = vectors or VectorIndex.empty()

    def vector(self, key):
        return self.vectors.vector_for(key)

    @classmethod
    def load(cls, data: Path, *, dense: bool, questions: bool):
        vocab = Vocabulary.read(data / "processed/ontology", questions=questions)
        if not dense:
            return cls(vocab)
        path = data / "indexes/semantic_v1/embeddings_openrouter.npz"
        if not path.is_file():
            raise FileNotFoundError("Thiếu vector. Chạy scripts/data/build_semantic_indexes.py --embed.")
        keys, texts = zip(*vocab.items())
        hashes = [hashlib.sha256(t.encode()).hexdigest() for t in texts]
        with np.load(path, allow_pickle=False) as saved:
            matrix = saved["vectors"][:len(keys)]
            if (
                str(saved["model_name"]) != OpenRouterEncoder.model_name
                or saved["chunk_ids"][:len(keys)].tolist() != list(keys)
                or saved["text_hashes"][:len(keys)].tolist() != hashes
                or matrix.shape != (len(keys), OpenRouterEncoder.dimension)
                or not np.isfinite(matrix).all()
                or not np.all(matrix.any(axis=1))
            ):
                raise ValueError("Chỉ mục ngữ nghĩa không khớp. Chạy lại build_semantic_indexes.py --embed.")
        return cls(vocab, VectorIndex(
            chunk_ids=list(keys), vectors=matrix,
            manifest={"model_name": OpenRouterEncoder.model_name},
        ))
