"""Offline checks for the generated question set and its ontology links."""

import hashlib
import json
import os
import re
import unicodedata
import unittest
from pathlib import Path
from collections import Counter

HERE = Path(__file__).resolve().parent
DATA = next(
    p / sub
    for p in HERE.parents
    for sub in ["artifact", "data/processed/ontology"]
    if (p / sub / "doc2query_v1.json").is_file()
)


def norm(t):
    return " ".join(unicodedata.normalize("NFC", t).casefold().split())


class TestDoc2Query(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((DATA / "doc2query_v1.json").read_text(encoding="utf-8"))
        cls.rows = cls.data["nodes"]
        cls.topics = cls.data["topic_cards"]
        cls.ontology = DATA / "ontology_v1.json"
        v = json.loads(cls.ontology.read_text(encoding="utf-8"))
        cls.index = {o["id"]: o for o in v["nodes"] + v["concepts"]}
        cls.by_id = {o["node_id"]: o for o in cls.rows}

    def test_same_ontology(self):
        self.assertEqual(
            hashlib.sha256(self.ontology.read_bytes()).hexdigest(),
            self.data["ontology_sha256"],
        )
        self.assertEqual(self.by_id.keys(), self.index.keys())
        self.assertEqual(len(self.rows), len(self.index))

    def test_levels(self):
        self.assertEqual(
            Counter(row["level"] for row in self.rows), {1: 2, 2: 25, 3: 150, 4: 2624}
        )
        for r in self.rows:
            self.assertEqual(len(r["questions"]), {1: 12, 2: 8, 3: 5, 4: 3}[r["level"]])
            self.assertEqual(len(r["path"]), r["level"])
            self.assertEqual(r["path"][-1], r["node_id"])
            self.assertEqual(r["name"], self.index[r["node_id"]]["name_vi"])
            for p, k in zip([None] + r["path"], r["path"]):
                self.assertEqual(self.index[k]["parent_id"], p)

    def test_unique_questions(self):
        ids = set()
        seen = set()
        for r in self.rows:
            for entry in r["questions"]:
                s = entry["text"]
                self.assertEqual(s.count("?"), 1)
                self.assertTrue(s.endswith("?"))
                self.assertNotRegex(s, r"[\n\r<>]|https?://")
                key = " ".join(re.findall(r"\w+", norm(s)))
                self.assertNotIn(key, seen)
                seen.add(key)
                expected = (
                    "d2q-"
                    + hashlib.sha256(
                        (r["node_id"] + "|" + norm(s)).encode("utf8")
                    ).hexdigest()[:16]
                )
                self.assertEqual(entry["question_id"], expected)
                ids.add(entry["question_id"])
        self.assertEqual(len(ids), 8846)

    def test_item_names(self):
        for r in self.rows:
            if r["level"] == 4 and r["path"][0] == "V":
                for q in r["questions"]:
                    self.assertIn(norm(r["name"]), norm(q["text"]))

    def test_topic_links(self):
        for r in self.rows:
            self.assertTrue(set(r["topic_ids"]) <= self.topics.keys())
            has_ref = any(self.topics[k]["reference_chunk_ids"] for k in r["topic_ids"])
            self.assertEqual(
                r["basis"],
                "overview"
                if r["level"] == 1
                else "topic_summary"
                if has_ref
                else "ontology",
            )
            self.assertEqual(
                r["mention_examples"], self.index[r["node_id"]]["mention_examples"]
            )
        self.assertEqual(
            sum(len(r["questions"]) for r in self.rows if r["basis"] == "ontology"), 11
        )

    def test_source_ids(self):
        corpus = DATA.parent / "chunks.jsonl"
        if not corpus.is_file():
            corpus = (
                Path(os.environ.get("BAGGAGE_ROOT", "."))
                / "data/processed/chunks.jsonl"
            )
        if not corpus.is_file():
            self.skipTest("Needs local corpus")
        with corpus.open(encoding="utf-8") as f:
            refs = {json.loads(line)["chunk_id"] for line in f}
        for g in self.topics.values():
            self.assertTrue(set(g["reference_chunk_ids"]) <= refs)
        for n in self.rows:
            self.assertTrue(set(n["mention_examples"]) <= refs)

    def test_meal_and_medical_purposes(self):
        def questions(name):
            row = next(r for r in self.rows if r["name"] == name and r["level"] == 4)
            return [norm(q["text"]) for q in row["questions"]]

        bread = questions("bánh mì")
        for term in ("xách tay", "ăn bánh mì", "nhập cảnh"):
            self.assertTrue(any(term in t for t in bread))
        pen = questions("bút tiêm insulin")
        for term in ("khoang", "soi chiếu", "sử dụng"):
            self.assertTrue(any(term in t for t in pen))
        for t in questions("sạc điện thoại bằng pin dự phòng trên máy bay"):
            self.assertIn("điện thoại", t)
        for t in questions("sạc lại pin dự phòng trên chuyến bay"):
            self.assertIn("pin dự phòng", t)
            self.assertNotIn("sạc điện thoại", t)


if __name__ == "__main__":
    unittest.main()
