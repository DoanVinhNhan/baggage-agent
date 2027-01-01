"""Compile general labels and local matches. No network or inference."""

import csv
import re
from corpus import docs, chunks, guides, PROC
from base import (
    HERE,
    TREE,
    ART,
    CACHE,
    OUT,
    EXT,
    MODEL,
    read,
    save,
    norm,
    digest,
    spent,
)
from collections import defaultdict, Counter
from itertools import chain


def split(t):
    return [x.strip() for x in t.split("|") if x.strip()]


def unique(values):
    seen = set()
    return [
        a.strip()
        for a in values
        if a and norm(a) and not (norm(a) in seen or seen.add(norm(a)))
    ]


def tsv(path):
    return csv.reader(
        (HERE / path).read_text().splitlines(), delimiter="\t", quoting=csv.QUOTE_NONE
    )


def write_tsv(name, fields, rows):
    with (OUT / "checks" / name).open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(fields)
        w.writerows(rows)


def tokens(t):
    return re.findall(r"[^\W_]+", norm(t).replace("₂", "2"))


def outputs():
    return (
        [("V", None, "Vật phẩm"), ("A", None, "Nghiệp vụ")]
        + list(
            dict.fromkeys((v["group_id"], k[0], v["group"]) for k, v in TREE.items())
        )
        + [(k, v["group_id"], v["name"]) for k, v in TREE.items()]
    )


def node(k, parent, name, en, aliases, origin):
    return dict(
        id=k,
        parent_id=parent,
        name_vi=name,
        name_en=en,
        aliases=unique(aliases),
        origin=origin,
    )


def anchors():
    for k, vi, en, *syn in chain(tsv("terms.tsv"), tsv("extra.tsv")):
        yield k, vi, en, split(syn[0]) if syn else []
    lines = (HERE / "actions.tsv").read_text().splitlines()
    assert len(lines) == 50
    for i, line in enumerate(lines, 1):
        for a in line.split(";"):
            vi, en, syn = a.strip().split("|")
            yield f"A{i:03}", vi, en, syn.split(",")


def allowed(k, v, e):
    n = int(k[1:])
    if k.startswith("A"):
        # Homogeneous intents only. Avoid using item nouns and unrelated substeps as actions.
        retain = {
            3: "ký gửi hành lý",
            5: "làm thủ tục ký gửi tại cửa",
            9: "tiêm thuốc|đo huyết áp|đo đường huyết",
            11: "đặt đồ lên kệ trên cao",
            13: "đo kích thước hành lý",
            14: "gộp hai vali làm một|tách một vali thành hai",
            15: "mua thêm hành lý xách tay|mua thêm hành lý quá cước",
            16: "trả thêm tiền cân",
            19: "niêm phong túi|dán nhãn hành lý|bọc đồ bằng nilon",
            20: "bảo quản trong hộp kín|kiểm tra rò rỉ",
            21: "ngắt kết nối pin",
            22: "xin chấp thuận mang vật nuôi",
            24: "yêu cầu hỗ trợ xuống máy bay",
            25: "bỏ vật kim loại vào khay",
            26: "lấy chất lỏng ra khỏi túi",
            27: "xác nhận niêm phong còn nguyên",
            29: "kiểm tra mã liên danh",
            30: "xác nhận hành lý thông chặng",
            31: "làm thủ tục nối chuyến",
            32: "soi chiếu lại hành lý",
            35: "khai báo hàng hóa",
            37: "khai báo hàng vượt định mức",
            41: "khai báo thực vật nhập cảnh",
            42: "khai báo động vật nhập cảnh",
            47: "khai báo hành lý thất lạc|theo dõi hành lý|hành lý bị gửi nhầm chuyến bay",
            50: "khiếu nại về hành lý",
        }
        return v in split(retain.get(n, ""))
    if n in (34, 45, 75, 79, 80, 81, 82, 83, 84, 85, 87):
        return False
    if n == 70 and v in ("diêm", "bật lửa", "hộp quẹt", "diêm que", "diêm hộp"):
        return False
    if n == 54 and e == "thermometer":
        return False
    if n == 7 and v == "kem":
        return False
    if n == 37 and "dự phòng" in v:
        return False
    if n in (43, 55) and re.search(
        "xe máy|xe (ôtô|ô tô)|thủy lực|cỡ lớn|xe tải|xe buýt|máy kéo", v
    ):
        return False
    if n == 19 and "găng tay" in v:
        return False
    if n == 21 and "ngoài cơ thể" in v:
        return False
    if n == 64 and "saxophone" in v and len(v.split()) > 3:
        return False
    if n == 63 and re.search(r"\d+ dây", v):
        return False
    if n == 76 and re.search("điện tử|nung nóng|vape|pod", v):
        return False
    if n == 38 and "máy ảnh" in v:
        return False
    if n == 41 and re.search(r"pin|bộ sạc|cánh quạt|bộ điều khiển|túi|hộp", v):
        return False
    if n == 72 and "khí " in v:
        return False
    if n == 22 and "nitơ lỏng" in v:
        return False
    if n == 51 and "mũi khoan" in v:
        return False
    if n == 68 and not re.search("^(bình|ống|hộp|chai) ", v):
        return False
    if n == 74 and not re.search(
        "^(túi|thùng|đá|bình giữ|nước đá|nitơ lỏng|hộp giữ|gel)", v
    ):
        return False
    if n == 96 and not re.search(
        "^(tiền (mặt|kim loại|xu)|séc|hối phiếu|ngân phiếu|ngoại tệ|thẻ (tín dụng|ghi nợ))",
        v,
    ):
        return False
    if n == 98 and not re.search(
        "giấy|cổ phiếu|trái phiếu|chứng (chỉ|từ)|hộ chiếu|vé |sổ |bằng |thẻ (căn cước|lên tàu)",
        v,
    ):
        return False
    if n in (25, 26) and re.search("kính áp tròng|không bánh|bariatric", v):
        return False
    if n == 69 and re.search("khử mùi|tóc|nước hoa", v):
        return False
    if n == 49 and re.search(
        "tủ |giường|bàn trà|ghế sofa|bàn ghế|máy hút bụi|cây lau|thùng rác|chổi", v
    ):
        return False
    if n == 10 and re.search("số [0-9]", v):
        return False
    if n == 33 and re.search("son môi|bút kẻ|phấn|chuốt mi", v):
        return False
    if n == 91 and v in ("quả", "củ", "hạt"):
        return False
    if n == 70 and v in ("khí nén", "khí đốt tự nhiên"):
        return False
    if n == 62 and re.search("sơ cứu|băng gạc|oxy|nẹp cố định|y tế", v):
        return False
    if re.search(
        r"(\d+\s*(ml|mg|mm|kg|mah|wh|lít|gam)\b|%|thiết bị công nghiệp|màu sắc|[{}|]|[一-鿿]|công suất lớn|con bò cười|thương hiệu|số lượng|được phép|bị cấm|tàu chiến|chống tăng|tên lửa|hạng nặng|tên gọi|rocket|^\W+$)",
        v,
    ):
        return False
    return (
        bool(re.search("[a-z]", e))
        and not re.search("[à-ỹ]", e)
        and 2 <= len(v) <= 76
        and 2 <= len(e) <= 80
    )


def source_indexes(entries):
    terms = defaultdict(set)
    for obj in entries:
        for val in [obj["name_vi"], obj["name_en"], *obj["aliases"]]:
            if val and len(val) > 1 and tokens(val):
                terms[tuple(tokens(val))].add(obj["id"])
    han = {x for x in terms if re.search("[一-鿿]", x[0])}
    root = {}
    for term, ids in terms.items():
        node = root
        for word in term:
            node = node.setdefault(word, {})
        node[None] = ids

    def match(text):
        words = tokens(text)
        out = set()
        for i, w in enumerate(words):
            if w not in root:
                continue
            index = root[w]
            j = i + 1
            if None in index:
                out.add((w,))
            while j < len(words) and words[j] in index:
                index = index[words[j]]
                j += 1
                if None in index:
                    out.add(tuple(words[i:j]))
        if re.search("[一-鿿]", text):
            for h in han:
                if h[0] in text:
                    out.add(h)
        for key in sorted(out):
            for mid in sorted(terms[key]):
                yield mid, " ".join(key)

    return terms, match


def catalogs():
    gs = defaultdict(list)
    for line in (EXT / "google-en.txt").read_text().splitlines()[1:]:
        i, p = line.split(" - ", 1)
        title = p.split(" > ")[-1]
        gs[tuple(tokens(title))].append("google:" + i)
        if title.endswith("s") and not title.endswith("ss"):
            gs[tuple(tokens(title[:-1]))].append("google:" + i)
    off = read(EXT / "food.json")
    for k, v in off.items():
        for lang in ("vi", "en"):
            if lang not in v.get("name", {}):
                continue
            title = v["name"][lang]
            gs[tuple(tokens(title))].append("off:" + k)
            if title.endswith("s") and not title.endswith("ss"):
                gs[tuple(tokens(title[:-1]))].append("off:" + k)
    return gs, len(off)


def main():
    labels = defaultdict(list)
    for k, v in tsv("labels.tsv"):
        labels[k].extend(split(v))
    facets = "Chất lỏng, gel và kem|Dạng xịt|Đồ uống có cồn|Sắc nhọn|Làm lạnh|Có mùi|Sinh nhiệt|Dễ cháy|Ăn mòn|Độc hại|Dễ vỡ|Niêm phong|Pin gắn trong|Pin tháo rời được|Pin không tháo rời được|Dễ hỏng".split(
        "|"
    )
    groups = [
        node(k, p, n, None, labels.get(k, []), "editorial") for k, p, n in outputs()
    ]
    flags = [
        node(f"F{i:02}", None, t, None, labels[f"F{i:02}"], "editorial")
        for i, t in enumerate(facets, 1)
    ]
    assert set(labels) <= {r["id"] for r in groups + flags}
    rows = read(CACHE / "selected.json")
    keep = read(CACHE / "screened.json")
    assert set(TREE) == set(rows) == set(keep)
    children = []
    seen = {}
    excluded = []
    candidate_map = []

    def put(k, vi, en, aliases, origin):
        ids = [(k[0], norm(t)) for t in (vi, en, *aliases) if t]
        if any(t in seen for t in ids):
            return next(seen[t] for t in ids if t in seen), False
        key = k + "-" + digest(k + "|" + norm(vi))[:12]
        entry = node(key, k, vi, en, aliases, origin)
        for t in ids:
            seen[t] = key
        children.append(entry)
        return key, True

    for k, vi, en, aliases in anchors():
        key, added = put(k, vi, en, aliases, "editorial")
        assert added, (vi, key)
    for k in TREE:
        for i, record in enumerate(rows[k]):
            _, vi, en, *aliases = record
            v = norm(vi)
            e = norm(en)
            if i not in keep[k] or not allowed(k, v, e):
                excluded.append((k, vi, en, "review"))
                continue
            key, new = put(k, vi, en, [], "llm")
            if not new:
                excluded.append((k, vi, en, "collision:" + key))
            else:
                candidate_map.append([key, k, i])
    byname = {norm(o["name_vi"]): o["id"] for o in children}

    def ref(s):
        return byname[norm(s)] if s not in TREE and not s.startswith("F") else s

    edges = []
    for a, rel, targets in tsv("relations.tsv"):
        for b in split(targets):
            edges.append([ref(a), rel, ref(b)])
    old = read(PROC / "ontology/ontology_v0.json")["categories"]
    crosswalk = {}
    for c, assign in zip(old, tsv("legacy.tsv"), strict=True):
        assert c["category_id"] == assign[0]
        crosswalk[c["category_id"]] = {
            key: target.split("|")
            for key, target in zip(c["subtypes"], assign[1:], strict=True)
        }
    entries = groups + flags + children
    all_ids = {x["id"] for x in entries}
    assert all(
        t in all_ids for m in crosswalk.values() for ids in m.values() for t in ids
    )
    idx, match = source_indexes(entries)
    legacy = []
    for c in old:
        for t in unique(c["aliases_vi"] + c["aliases_en"] + c["canonical_terms"]):
            legacy.append(
                dict(
                    term=t,
                    previous=c["category_id"],
                    targets=sorted(idx.get(tuple(tokens(t)), ())),
                )
            )
    print("Unmapped", [r["term"] for r in legacy if not r["targets"]])
    today = []
    ext, count = catalogs()
    evidence = defaultdict(list)
    mentions = defaultdict(Counter)
    reference = defaultdict(set)
    hit_table = []
    for term, ids in idx.items():
        for i in ids:
            if i.startswith("V") and "-" in i:
                for a in ext.get(term, ()):
                    if a.startswith("off:") and int(i[1:4]) > 14:
                        continue
                    reference[i].add(a)
    for i, page in enumerate((EXT / "faa.txt").read_text().split("\f"), 1):
        if i == 1:
            page = page[page.find("Item ") :]
        first_cols = "\n".join(line[:64] for line in page.splitlines())
        for key, t in match(first_cols):
            if key.startswith("V") and "-" in key:
                reference[key].add("faa:p" + str(i))
    for doc, rs in chunks.items():
        ids = set()
        head = set()
        g = guides[doc]
        matched = set()
        for r in rs:
            ids_now = set()
            for key, t in match(r["body"]):
                ids.add(key)
                matched.add(r["chunk_id"])
                ids_now.add(key)
                mentions[key][t] += 1
                hit_table.append((key, doc, r["chunk_id"], t))
            for key in sorted(ids_now):
                evidence[key].append(r["chunk_id"])
        for key, t in match(
            g["summary"] + " " + " ".join(x["title"] for x in g["outline"])
        ):
            head.add(key)
        today.append(
            [
                doc,
                docs[doc]["language"],
                len(rs),
                len(g["outline"]),
                len(matched),
                len([k for k in ids if "-" in k]),
                len(ids),
                len(head),
                ",".join(sorted(x for x in ids.union(head) if "-" not in x)),
            ]
        )
    for obj in entries:
        k = obj["id"]
        # References are exact lexical hits, never evidence of a permission or ban.
        obj["mention_count"] = len(evidence[k])
        obj["mention_examples"] = evidence[k][:4]
        if reference[k]:
            obj["catalog_refs"] = sorted(reference[k])
        if "-" in k:
            obj["review_status"] = (
                "candidate" if obj["origin"] == "llm" else "curated_term"
            )
    writes = {
        "ontology_version": "1.0.0-draft",
        "use": "retrieval_vocabulary_only",
        "model": MODEL,
        "nodes": groups,
        "facets": flags,
        "concepts": children,
        "relations": edges,
        "legacy": legacy,
        "legacy_subtype_hints": crosswalk,
    }
    save(ART / "ontology_v1.json", writes)
    save(OUT / "checks" / "candidate-selection.json", candidate_map)
    write_tsv("matches.tsv", ["id", "source", "chunk", "term"], hit_table)
    write_tsv(
        "documents.tsv",
        [
            "source",
            "lang",
            "chunks",
            "sections",
            "matching_chunks",
            "l4",
            "all",
            "summary_outline",
            "parents",
        ],
        today,
    )
    write_tsv("excluded.tsv", ["branch", "vi", "en", "reason"], excluded)
    branch_rows = []
    for k, r in TREE.items():
        items = [x for x in children if x["parent_id"] == k]
        direct = {x["id"] for x in items if x["mention_count"]}
        branch_rows.append(
            [
                k,
                r["group"],
                r["name"],
                len(items),
                len(direct),
                sum(bool(x.get("catalog_refs")) for x in items),
                sum(x["origin"] == "llm" for x in items),
                len(evidence[k]),
            ]
        )
    write_tsv(
        "branches.tsv",
        [
            "id",
            "group",
            "name",
            "terms",
            "body_hit",
            "external_hit",
            "llm",
            "parent_hits",
        ],
        branch_rows,
    )
    m = Counter(o["id"][0] for o in children)
    audit = dict(
        sources=len(docs),
        chunks=sum(len(x) for x in chunks.values()),
        sections=sum(len(g["outline"]) for g in guides.values()),
        generated=len(read(CACHE / "generated.json")),
        items=m["V"],
        actions=m["A"],
        total=len(children),
        source_hits=sum(bool(x["mention_count"]) for x in children),
        ext_hits=sum(bool(x.get("catalog_refs")) for x in children),
        catalog_counts={
            "google": len((EXT / "google-en.txt").read_text().splitlines()) - 1,
            "off": count,
        },
        origins=Counter(x["origin"] for x in children),
        coverage_by_type=Counter(
            y.split(":")[0]
            for x in children
            for y in set(a.split(":")[0] for a in x.get("catalog_refs", []))
        ),
        documents_with_matches=sum(bool(x[4]) for x in today),
        matched_chunks=sum(x[4] for x in today),
        legacy_matched=sum(bool(r["targets"]) for r in legacy),
        legacy_total=len(legacy),
        rounds=read(CACHE / "rounds.json"),
        empty=[x[0] for x in branch_rows if not x[3]],
        llm_cost_usd=round(spent(), 8),
    )
    print({k: v for k, v in audit.items() if k != "rounds"})
    save(OUT / "checks" / "metrics.json", audit)


if __name__ == "__main__":
    main()
