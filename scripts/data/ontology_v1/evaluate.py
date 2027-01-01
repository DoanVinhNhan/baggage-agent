"""Offline evaluation only. None of the benchmark questions are used in generation."""

import csv
import os
from pathlib import Path
from lookup import Vocabulary
from base import OUT, ART

# One row per benchmark. Separate explicitly requested concepts with spaces.
EXPECTED = {
    "I": """V044 V044 A013
V056
V032 A025
V091 A019
V049 A012
V019 V019 V074 A025
V053 V052
V048 A018
F03 A027 A031
V044 A013
V078
A016
V026 A022
V063 V044
V049
V045 A003
V003 A035
V015 V038 V035 A005
V056 A025
A018
V005 V074
V021 A009
A031
V030 V069
A014
V033 V068
A029 A013
V052 V052 V068
V044 V046
A013""",
    "F": """VG01
V044 A013
VG03 A001
V044 A012
VG06
A014
-
A012
V003
V044 A013
V039
A018
VG06 A045
VG05
A031
V044 A012
F05
V027
A016
V012 A025
V033
A015 A002
F03
V044 A016
V031 F01
A015
VG11 A004
V019
V038 V046
A022""",
}


def evaluate(v):
    results = []
    for prefix, filename in zip(
        ("I", "F"),
        ("independent-baggage-questions-30.txt", "baggage-flexibility-bench-30.txt"),
    ):
        lines = (
            (Path(os.environ.get("BENCH_DIR", str(OUT.parent.parent))) / filename)
            .read_text()
            .splitlines()
        )
        for i, (line, goal) in enumerate(
            zip(lines, EXPECTED[prefix].splitlines(), strict=True), 1
        ):
            hits = v.lookup(line)
            used = set()
            missing = []
            if goal != "-":
                for k in goal.split():
                    h = next(
                        (
                            m
                            for m in hits
                            if k in m["path"] and tuple(m["span"]) not in used
                        ),
                        None,
                    )
                    if h:
                        used.add(tuple(h["span"]))
                    else:
                        missing.append(k)
            n = 0 if goal == "-" else len(goal.split())
            results.append(
                [
                    prefix + f"{i:02}",
                    line,
                    goal,
                    n,
                    n - len(missing),
                    " ".join(missing),
                    ", ".join(m["match"] + "→" + m["id"] for m in hits),
                ]
            )
    with (OUT / "checks" / "evaluation.tsv").open(
        "w", encoding="utf-8", newline=""
    ) as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(
            ["case", "question", "expected", "targets", "found", "missing", "hits"]
        )
        w.writerows(results)
    for key in ["I", "F", ""]:
        rows = [r for r in results if r[0].startswith(key) and r[3]]
        print(
            key or "All",
            sum(r[4] for r in rows),
            sum(r[3] for r in rows),
            sum(not r[5] for r in rows),
            len(rows),
            "no match",
            sum(not r[4] for r in rows),
        )
    return results


if __name__ == "__main__":
    evaluate(Vocabulary(ART / "ontology_v1.json"))
