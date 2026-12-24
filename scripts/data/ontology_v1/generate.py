"""Generate labels only from the generic taxonomy. Never reads the baggage documents."""

import collections
import re
import sys
from base import TREE, CACHE, call, batch, save, norm

groups = collections.defaultdict(list)
for code, t in TREE.items():
    groups[t["group_id"]].append(code)
pilot = ["V001", "V016", "V034", "V079", "A006"]
angles = {
    "A": "Liệt kê các loại phổ biến hằng ngày, tách các nhóm nhỏ trước khi liệt kê. Ưu tiên từ người dùng nói. Bao quát cả nhánh.",
    "B": "Tập trung đồ hay mang hay tình huống khách thật hay gặp khi đi máy bay. Cân nhắc cả khách gia đình, du lịch, công tác.",
    "C": "Tìm những loại thực sự tồn tại, ít phổ biến, đặc thù dễ bỏ quên trong hành lý cá nhân. Chỉ lấy ứng viên rõ nghĩa.",
    "D": "Ưu tiên ví dụ ở Việt Nam, hàng mang về làm quà hoặc khi đi quốc tế, tên gọi vùng miền có thật. Tránh lặp cách viết.",
}


def system(axis):
    return (
        """Soạn từ điển song ngữ phục vụ tìm tài liệu cho hành khách. Chỉ đề xuất tên, KHÔNG đưa quy định, kết luận, hạn mức, tên hãng, tên thương hiệu, số đo, hướng dẫn sử dụng hay chế tạo. """
        + (
            """Lấy từng vật phẩm có tên cụ thể, không ghép nhiều đồ vào một dòng, phân biệt thiết bị với pin, phụ kiện, thuốc với dụng cụ. Không tạo tên giả, không nhân bản theo màu, kích cỡ, dung lượng hay mẫu mã. Bao quát theo độ rộng hợp lý. """
            if axis == "V"
            else """Chỉ lấy từng tình huống cụ thể, đặt tên L4 bằng cụm động từ ngắn, alias là cách nói tắt tự nhiên của hành khách. Không trả lời câu hỏi. Tránh liệt kê theo từng vật phẩm khi ý giống nhau. """
        )
        + """Mỗi dòng có dạng [mã nhánh, tên tiếng Việt chuẩn, tên tiếng Anh, cách gọi VI khác, cách gọi khác nữa]. Mọi ô là chuỗi. Hai ô alias có thể bỏ nếu không có đồng nghĩa thật. Không dùng tên bao quát làm alias, không bịa. Mỗi dòng phải nằm đúng nhóm. Trả về duy nhất JSON object với key rows là mảng các dòng dạng mảng, có thể rỗng. """
    )


def valid(obj, keys, need=False):
    rows = obj.get("rows")
    if not isinstance(rows, list):
        return False
    clean = []
    for r in rows:
        if need and isinstance(r, list) and len(r) >= 2 and isinstance(r[0], str):
            if re.fullmatch("[AV][0-9]+[a-zA-Z.0-9_-]*", r[0]):
                r = [keys[0], *r[1:]]
            elif r[0] not in keys:
                r = [keys[0], *r]
        if (
            not isinstance(r, list)
            or len(r) < 3
            or not all(isinstance(t, str) for t in r[:3])
        ):
            continue
        if r[0].strip() in keys and r[1].strip() and r[2].strip():
            clean.append(
                [
                    r[0].strip(),
                    r[1].strip(),
                    r[2].strip(),
                    *(t for t in r[3:5] if isinstance(t, str) and t.strip()),
                ]
            )
    obj["rows"] = clean
    return (not need and not rows) or (bool(clean) and len(clean) >= 0.5 * len(rows))


def request(k):
    r = TREE[k]
    info = f"Chỉ sinh các ví dụ thuộc tập con của «{r['name']}» ({k}). Ngữ cảnh rộng: {r['group']}. Đặt mã {k} ở ô đầu. Chỉ giữ dòng mà tên là một loại cụ thể của «{r['name']}». Loại bỏ nhóm lân cận."
    goal = "tối đa 26" if k[0] == "V" else "tối đa 9"
    if k in {
        "V034",
        "V045",
        "V078",
        "V079",
        "V085",
        "V087",
        "V008",
        "V036",
        "V022",
        "V075",
        "V093",
        "V066",
    }:
        goal = "tối đa 5"
    if k.startswith("A"):
        info = f'Chỉ lấy hành động cụ thể thuộc chủ đề «{r["name"]}». Không liệt kê tên đồ vật. Mọi dòng cùng mã {k}. Định dạng cố định {{"rows":[["{k}","động từ + cụm từ tiếng Việt","English action phrase","cách nói khác"]]}}.'
    return call(
        "initial-" + k,
        system(k[0]) + angles["A"],
        info
        + f" Cho {goal} dòng. Nhánh hẹp có thể chỉ cần 1–3. Ưu tiên đúng nghĩa, không cần đạt số lượng. Có thể ghi mảng subgroups gồm tên phân nhóm nhỏ trước rows.",
        2400,
        lambda o: valid(o, [k], True),
        0.3,
    )


def bygroup(job):
    g, a = job
    ks = groups[g]
    prefix = (
        TREE[ks[0]]["group"] + "\n" + "\n".join(k + " " + TREE[k]["name"] for k in ks)
    )
    return call(
        "extras-" + g + a,
        system(g[0])
        + angles[a]
        + f' Mã nhánh ở cột đầu PHẢI nằm trong danh sách, ví dụ ["{ks[0]}","tên","name"]. KHÔNG tạo mã mới.',
        prefix
        + "\nMỗi mã ở trên cho tối đa "
        + ("6" if g[0] == "V" else "3")
        + " dòng tiêu biểu. Không dùng mã khác, được phép để trống nhánh.",
        max(1600, len(ks) * 470),
        lambda o: valid(o, ks),
        0.45,
    )


def flat(data, phase):
    return [[phase, *row] for o in data.values() for row in o["rows"]]


def review(job):
    g, seq, vs = job
    ks = groups[g]
    lines = [
        k + " " + TREE[k]["name"] + " → " + ", ".join(vs[i]) for i, k in enumerate(ks)
    ]
    prompt = TREE[ks[0]]["group"] + "\n" + "\n".join(lines)
    note = """Rà soát phần thiếu trong danh sách đã có sau mũi tên. Chỉ trả phần bổ sung rất cần thiết có tên PHỔ BIẾN, độc lập, chưa xuất hiện dưới dạng khác. Không mở rộng tùy tiện, không lặp theo thành phần hay biến thể. Mỗi mã tối đa 3 dòng mới, hãy trả rows rỗng nếu nhóm đã đủ hoặc chỉ còn biến thể. """
    return call(
        f"review-{g}-{seq}",
        system(g[0]) + note + f' Giữ đúng mã như ["{ks[0]}","tên","name"].',
        prompt,
        max(900, len(ks) * 170),
        lambda o: valid(o, ks),
        0.1,
    )


def uniq(rows, ks):
    seen = set()
    m = {k: [] for k in ks}
    for a, k, vi, en, *aliases in rows:
        if k not in ks:
            continue
        keys = {(k, norm(x)) for x in [vi, en] if x}
        if not seen.intersection(keys):
            m[k].append(vi)
        seen.update(keys)
    return tuple(tuple(m[k]) for k in ks)


def run():
    if sys.argv[1:] == ["pilot"]:
        result = batch(request, pilot, 4)
        for k, r in result.items():
            print(k, len(r["rows"]), r["rows"][:2])
        return
    primary = batch(request, TREE, 14)
    data = flat(primary, "A")
    save(CACHE / "first.json", data)
    print("Góc nhìn B C D", flush=True)
    extra = batch(bygroup, [(g, a) for g in groups for a in "BCD"], 9)
    for (g, a), res in extra.items():
        data += flat({g: res}, a)
    save(CACHE / "initial.json", data)
    quiet = collections.Counter()
    logs = []
    for seq in range(1, 6):
        jobs = [(g, seq, uniq(data, ks)) for g, ks in groups.items() if quiet[g] < 2]
        if not jobs:
            break
        print("Rà soát", seq, flush=True)
        for (g, _, before), res in batch(review, jobs, 8).items():
            ks = groups[g]
            data += flat({g: res}, "R" + str(seq))
            after = uniq(data, ks)
            total = sum(map(len, before))
            new = sum(map(len, after)) - total
            quiet[g] = quiet[g] + 1 if new < 0.02 * max(1, total) else 0
            logs.append(
                dict(group=g, round=seq, before=total, added=new, quiet=quiet[g])
            )
        save(CACHE / "rounds.json", logs)
        save(CACHE / "generated.json", data)
    print(
        "Rows",
        len(data),
        "groups saturated",
        sum(x >= 2 for x in quiet.values()),
        flush=True,
    )


if __name__ == "__main__":
    run()
