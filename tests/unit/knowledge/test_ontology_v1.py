import json
import unittest
import unicodedata
from pathlib import Path
import importlib.util

HERE = Path(__file__).resolve().parent
LOOKUP = HERE / "lookup.py"
if not LOOKUP.exists():
    ROOT = next(p for p in HERE.parents if (p / "data/raw/catalog.json").exists())
    LOOKUP = ROOT / "scripts/data/ontology_v1/lookup.py"
mod = importlib.util.spec_from_file_location("lookup", LOOKUP)
m = importlib.util.module_from_spec(mod)
mod.loader.exec_module(m)


class TestOntology(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(m.default_file().read_text(encoding="utf-8"))
        cls.v = m.Vocabulary()
        cls.ids = set(cls.v.nodes)

    def branch(self, text):
        return [
            h["path"][-2] if len(h["path"]) == 4 else h["id"]
            for h in self.v.lookup(text)
        ]

    def test_unique_stable_ids(self):
        self.assertEqual(
            len(self.ids),
            sum(len(self.data[s]) for s in ("nodes", "concepts", "facets")),
        )
        self.assertEqual(len(self.data["nodes"]), 177)

    def test_depth_and_branch_coverage(self):
        parents = set()
        for obj in self.data["concepts"]:
            path = self.v.path(obj["id"])
            self.assertEqual(len(path), 4)
            self.assertTrue(obj["name_en"] and obj["name_vi"])
            parents.add(obj["parent_id"])
        self.assertEqual(len(parents), 150)

    def test_all_relations_resolve(self):
        for a, rel, b in self.data["relations"]:
            self.assertIn(a, self.ids)
            self.assertIn(b, self.ids)
            self.assertNotEqual(a, b)
            self.assertIn(
                rel,
                {
                    "may_contain",
                    "may_have_feature",
                    "has_feature",
                    "related_to",
                    "used_for",
                    "used_with",
                },
            )

    def test_legacy(self):
        for r in self.data["legacy"]:
            self.assertTrue(r["targets"])
            self.assertFalse(set(r["targets"]) - self.ids)
        self.assertEqual(
            sum(len(g) for g in self.data["legacy_subtype_hints"].values()), 50
        )

    def test_references(self):
        root = next(
            (
                p
                for p in [*LOOKUP.parents, Path.cwd()]
                if (p / "data/processed/chunks.jsonl").is_file()
            ),
            None,
        )
        if not root:
            import os

            root = Path(os.environ.get("BAGGAGE_ROOT", "."))
        path = root / "data/processed/chunks.jsonl"
        if not path.exists():
            self.skipTest("Needs local corpus")
        ref = {json.loads(line)["chunk_id"] for line in path.read_text().splitlines()}
        for o in self.v.nodes.values():
            self.assertTrue(set(o["mention_examples"]) <= ref)
            self.assertEqual(len(o["mention_examples"]), min(o["mention_count"], 4))

    def test_names_and_meals(self):
        self.assertEqual(self.branch("bánh mì mang lên ăn"), ["V001", "A006"])
        self.assertEqual(self.branch("ngồi ăn"), ["A006"])
        self.assertEqual(self.branch("đàn violin"), ["V063"])
        self.assertEqual(self.branch("pin AA"), ["V035"])
        self.assertEqual(self.branch("pin dự phòng"), ["V034"])
        self.assertEqual(self.branch("hộp quẹt"), ["V078"])
        self.assertEqual(self.branch("bao diêm"), ["V079"])

    def test_unicode(self):
        self.assertEqual(
            self.branch(unicodedata.normalize("NFD", "nước mắm")), ["V009"]
        )
        self.assertEqual(self.branch("loa bluetooth"), ["V039"])
        self.assertEqual(self.branch("sua rua mat"), ["V029"])
        self.assertTrue(self.v.lookup("sua rua mat")[0]["accent_folded"])

    def test_distinct_items(self):
        r = self.v.lookup("bút tiêm insulin và kim tiêm insulin")
        self.assertEqual(len(r), 2)
        self.assertNotEqual(r[0]["id"], r[1]["id"])
        self.assertEqual(self.branch("insulin"), ["VG03"])
        self.assertEqual(self.branch("bút tiêm insulin"), ["V019"])

    def test_qualifiers_not_assumed(self):
        r = self.v.lookup("máy uốn tóc")
        self.assertEqual(len(r), 1)
        self.assertIn(("may_contain", "V068"), r[0]["hints"])
        self.assertNotIn(("has_feature", "V068"), r[0]["hints"])

    def test_no_invented_labels(self):
        self.assertEqual(self.v.lookup("zzzqxxyy"), [])
        for n in self.v.nodes.values():
            self.assertFalse({"allowed", "prohibited", "decision", "rules"} & set(n))

    def test_no_shadow_labels(self):
        for ids in self.v.terms.values():
            self.assertLessEqual(len([k for k in ids if "-" in k]), 1)


if __name__ == "__main__":
    unittest.main()
