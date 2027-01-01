"""Reverse audit, separate from generation; observations never change the vocabulary."""

import re
from base import ART, read, norm
from compile_tree import source_indexes, catalogs, tokens, write_tsv
from corpus import chunks
from collections import defaultdict


def main():
    tree = read(ART / "ontology_v1.json")
    entries = tree["nodes"] + tree["facets"] + tree["concepts"]
    idx, match = source_indexes(entries)
    cats, _ = catalogs()
    seen = defaultdict(set)
    for doc, rs in chunks.items():
        for r in rs:
            for word in re.split(r"[\n;:,•|(){}/]+", r["body"]):
                label = norm(
                    re.sub(
                        r"^(?:(?:\d+[.)]?|[a-z]\)|[ivx]+\.|[-*•])\s+)+",
                        "",
                        word.strip(" -*.\t"),
                    )
                )
                label = re.sub(
                    r"^(?:các loại|bao gồm|các|và|hoặc|such as|including|or|and)\s+",
                    "",
                    label,
                )
                key = tuple(tokens(label))
                if (
                    1 <= len(key) <= 6
                    and 3 <= len(label) <= 52
                    and not any(c.isdigit() for c in label)
                    and not re.search(r"https?|^([_*#]+|www)", label)
                ):
                    seen[key].add((doc, r["chunk_id"], label))
    exact = []
    pending = []
    for key, ls in sorted(seen.items()):
        doc, ref, term = sorted(ls)[0]
        if key in idx:
            exact.append([term, ",".join(sorted(idx[key])), len(ls), ref])
        elif key in cats or (
            doc in ("vn-caav-qd-1541", "vna-restricted-baggage", "vn-han-baggage-guide")
            and not any(match(term))
            and len(key) <= 4
        ):
            pending.append(
                [term, len(ls), ref, ",".join(sorted(cats.get(key, []))[:4])]
            )
    write_tsv("found-terms.tsv", ["term", "ids", "locations", "example"], exact)
    write_tsv("review-terms.tsv", ["term", "locations", "example", "external"], pending)
    print("Enumerations", len(exact), len(pending))
    print(" / ".join(t[0] for t in pending if t[3])[:1600])
    print(" / ".join(t[0] for t in pending if not t[3])[:1050])


if __name__ == "__main__":
    main()
