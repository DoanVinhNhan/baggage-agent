"""Local, lexical ontology lookup. No LLM calls and no determination of permissions."""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path


def tokenize(text):
    return re.findall(
        r"[^\W_]+", unicodedata.normalize("NFC", text).lower().replace("₂", "2")
    )


def fold(token):
    return "".join(
        c
        for c in unicodedata.normalize("NFD", token.replace("đ", "d"))
        if not unicodedata.combining(c)
    )


def default_file():
    here = Path(__file__).resolve()
    for parent in here.parents:
        for sub in (
            "ontology_v1.json",
            "artifact/ontology_v1.json",
            "data/processed/ontology/ontology_v1.json",
        ):
            if (parent / sub).exists():
                return parent / sub
    raise FileNotFoundError("Thiếu ontology_v1.json")


class Vocabulary:
    def __init__(self, path=None):
        data = json.loads(Path(path or default_file()).read_text(encoding="utf-8"))
        self.nodes = {
            n["id"]: n
            for section in ("nodes", "concepts", "facets")
            for n in data[section]
        }
        self.terms = defaultdict(set)
        self.folded = defaultdict(set)
        self.links = defaultdict(list)
        for s, kind, target in data["relations"]:
            self.links[s].append((kind, target))
        for k, node in self.nodes.items():
            if node["parent_id"] is None and k in ("A", "V"):
                continue
            for label in [node["name_vi"], node["name_en"], *node["aliases"]]:
                if not label:
                    continue
                seq = tuple(tokenize(label))
                if not seq:
                    continue
                self.terms[seq].add(k)
                if len(seq) > 1:
                    self.folded[tuple(map(fold, seq))].add(k)
        self.maxsize = max(map(len, self.terms))

    def path(self, k):
        ids = []
        while k:
            ids.append(k)
            k = self.nodes[k]["parent_id"]
        return ids[::-1]

    def lookup(self, text):
        """Give the longest non-overlapping phrases on each axis. Keep genuine ambiguity."""
        words = tokenize(text)
        candidates = []
        for i in range(len(words)):
            for n in range(min(self.maxsize, len(words) - i), 0, -1):
                part = tuple(words[i : i + n])
                exact = self.terms.get(part)
                ids = exact or (
                    self.folded.get(part) if all(w.isascii() for w in part) else None
                )
                if ids:
                    for k in sorted(ids):
                        candidates.append((i, n, k, not bool(exact)))
        taken = defaultdict(set)
        hits = []
        for i, n, k, possible in sorted(
            candidates, key=lambda h: (-h[1], h[0], h[3], -len(self.path(h[2])), h[2])
        ):
            path = self.path(k)
            axis = k[0]
            if taken[axis].intersection(range(i, i + n)):
                if not any(
                    m["span"] == [i, i + n]
                    and m["id"][0] == axis
                    and k not in m["path"]
                    for m in hits
                ):
                    continue
            taken[axis].update(range(i, i + n))
            hints = [
                (rel, target) for parent in path for rel, target in self.links[parent]
            ]
            hits.append(
                {
                    "id": k,
                    "name": self.nodes[k]["name_vi"],
                    "path": path,
                    "match": " ".join(words[i : i + n]),
                    "span": [i, i + n],
                    "accent_folded": possible,
                    "hints": hints,
                }
            )
        return sorted(hits, key=lambda m: m["span"])


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("text")
    p.add_argument("--file", type=Path)
    args = p.parse_args()
    v = Vocabulary(args.file)
    hits = v.lookup(args.text)
    if not hits:
        print("Chưa có cụm từ khớp. Giữ nguyên câu hỏi để tra cứu rộng hơn.")
    for h in hits:
        print(h["match"], " → ", " › ".join(v.nodes[k]["name_vi"] for k in h["path"]))
        for rel, target in h["hints"]:
            print("   ", rel, "·", v.nodes[target]["name_vi"])
