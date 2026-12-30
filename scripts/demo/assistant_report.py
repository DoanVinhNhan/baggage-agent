"""Render the demo's synthetic JSON traces locally. No calls to an LLM or partner."""

import argparse
import json
from html import escape
from os.path import relpath
from pathlib import Path

TITLES = {
    "none": "Không có đối tác",
    "compare-one-13": "Chỉ có nhóm 13",
    "many": "Nhiều nhóm cùng bật",
    "direct": "Một viên pin, hai loại hành lý",
    "mixed": "Kiểm tra pin trước, bổ sung ngày sau",
    "inventory": "Vali thật và phương án giả định",
    "new-bag": "Yêu cầu tạo mới kiện A",
    "preloaded": "Vali A đã có dữ liệu mẫu từ đầu",
    "chat": "Lời cảm ơn",
    "follow-up": "Weather hỏi thêm ngày",
    "one-4": "Nhóm 4 · Planner",
    "one-5": "Nhóm 5 · Travel",
    "one-9": "Nhóm 9 · Travel",
    "one-13": "Nhóm 13 · Weather",
    "one-8": "Nhóm 8 · Food",
    "one-10": "Nhóm 10 · News",
}


def pretty(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def route(row):
    steps = []
    for event in row["events"]:
        if event["event"] == "observation" and event["tool"] == "load_skill" and "name" in event["value"]:
            steps.append("Skill · " + event["value"]["name"])
        if event["event"] == "expert":
            label = "Gốc · " + event["mode"]
            if not event["received"]:
                label += " (lỗi)"
            steps.append(label)
        if event["event"] == "partner":
            steps.append(event["to"] + ("" if event["received"] else " (thiếu dữ liệu)"))
    return " → ".join(steps) if steps else "Điều phối tự trả lời"


def describe(row):
    """Lines contain only the observed application boundary and returned text."""
    for event in row["events"]:
        kind, n = event["event"], event.get("step")
        if kind == "inventory":
            yield "Baggage Agent kiểm kê hành lý", [
                ("Gọi công cụ", pretty(event["calls"])), ("Nhận", pretty(event["results"])),
            ]
        if kind == "partner":
            yield f'Bước {n} · {event["to"]} · {event["capability"]} (mô phỏng)', [
                ("Gửi", pretty(event["sent"])),
                ("Nhận", (event["received"].get("text") or pretty(event["received"].get("data")))
                 if event["received"] else "Không có dữ liệu hợp lệ."),
            ]
        elif kind == "expert":
            result, sent = event["received"], event["sent"]
            fields = [("Câu hỏi gửi đến Baggage Agent", sent["question"]),
                      ("Phiên trước khi gọi", pretty({k: v for k, v in sent.items() if k != "question"}))]
            if result:
                fields.append(("Baggage Agent trả về · " + result["kind"], result["render"]))
                if "after" in event:
                    fields.append(("Phiên sau khi gọi", pretty(event["after"])))
            else:
                fields.append(("Chưa có kết quả hợp lệ", event.get("error", "") + " " + event.get("reason", "")))
            yield f'Bước {n} · BaggageAgent · {event["mode"]}', fields
        elif kind == "observation" and event["tool"] == "load_skill" and "name" in event["value"]:
            yield f"Bước {n} · Nạp skill", [("Tên", event["value"]["name"])]
        elif kind == "observation" and event["value"].get("error"):
            yield f'Bước {n} · {event["tool"]}', [("Lỗi trả về cho điều phối", event["value"]["error"])]
        elif kind == "validation":
            yield f"Bước {n} · Kiểm tra nguồn", [("Phản hồi gửi lại cho model", event["error"])]
        elif kind == "failure":
            yield f"Bước {n} · Điều phối", [("Lỗi", event["error"])]


def load(directory):
    pairs = []
    for path in directory.glob("*.json"):
        row = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(row, dict) or not row.get("events") or "case" not in row:
            continue
        pairs.append((path, row))
    order = list(TITLES)
    return sorted(pairs, key=lambda p: (order.index(p[1]["case"]) if p[1]["case"] in order else len(order),
                                       p[1]["case"], p[1]["turn"]))


def build(directory, extra=()):
    pairs = load(directory)
    for folder in extra:
        pairs.extend(load(folder))
    if not pairs:
        raise ValueError("Không có trace mẫu.")
    total = sum(sum(r["requests"].values()) for _, r in pairs)
    usages = [u for _, r in pairs for u in r["usage"]]
    cost = sum(u.get("cost") or 0 for u in usages)
    billed = sum(u.get("cost") is not None for u in usages)
    title = "Baggage Assistant · Nhật ký chạy thử"
    models = ", ".join(sorted({r["model"] for _, r in pairs}))
    pipelines = ", ".join(sorted({r["pipeline"] for _, r in pairs}))
    subtitle = (f'{len(set(r["case"] for _, r in pairs))} kịch bản · {len(pairs)} lượt khách · '
                f'{models} · {pipelines} · BM25')
    notice = ("Baggage Assistant và Baggage Agent gọi model thật. Nhóm đối tác dùng dữ liệu mẫu, chưa qua Broker. "
              "Câu hỏi cho đối tác do model viết. Bên đối tác sử dụng hội thoại mẫu theo dịch vụ. "
              "Ngày tham chiếu mô phỏng là 30/12/2026. Các phản hồi được giữ nguyên để đánh giá, "
              "kể cả nội dung chưa đủ căn cứ hoặc có lỗi. Đây là dữ liệu thử nghiệm.")
    summary = (f"OpenRouter ghi nhận {cost:.5f} USD trên {billed}/{total} yêu cầu có trường chi phí "
               "trong các lượt dưới đây. Số liệu chưa bao gồm các lần chạy thử khác.")
    def label_for(path, row):
        name = TITLES.get(row["case"], row["case"])
        if path.parent == directory:
            return name
        return "Chạy lại · " + name

    md = [f"# {title}", subtitle, notice, summary, "| Ca | Lượt | Đã gọi | Loại kết quả gốc | Trace |\n"
          "|---|---|---|---|---|"]
    nav, articles = [], []
    for path, row in pairs:
        case = row["case"]
        label = label_for(path, row)
        md[-1] += (f'\n| {label} | {row["turn"]} | {route(row)} | {row["kind"] or "—"} | '
                   f'[JSON]({relpath(path, directory)}) |')
    for path, row in pairs:
        case, turn = row["case"], row["turn"]
        label = label_for(path, row) + (f" · lượt {turn}" if case in ("direct", "mixed", "inventory", "new-bag", "preloaded", "follow-up") else "")
        groups = ", ".join(map(str, row["online"])) or "không có"
        metrics = (f'Đối tác bật ({groups}) · {row["seconds"]:.2f} giây · '
                   f'{row["requests"]["supervisor"]} lượt model điều phối · '
                   f'{row["requests"]["core"]} lượt model gốc · {row["tokens"]:,} token')
        md += [f"## {label}", metrics, f'**Người dùng**\n\n{row["question"]}', f"**{route(row)}**"]
        anchor = escape(path.parent.name + "-" + path.stem)
        nav.append(f'<a href="#{anchor}">{escape(label)}</a>')
        body = [f'<article id="{anchor}"><small>{escape(case)} / {turn}</small>',
                f'<h2>{escape(label)}</h2><p class="meta">{escape(metrics)}</p>',
                '<h3>Người dùng</h3>', f'<blockquote>{escape(row["question"])}</blockquote>',
                f'<p class="route">{escape(route(row))}</p>']
        if case == "one-4" and any("hạng phổ thông" in e.get("sent", {}).get("question", "").lower()
                                   for e in row["events"] if e["event"] == "expert"):
            info = "Lượt này model tự gán hạng vé. Đã bổ sung kiểm tra sau lần chạy, chưa thử lại với model thật."
            md.append(info)
            body.append(f'<p class="caution">{info}</p>')
        if case == "preloaded":
            info = "Vali A đã có sẵn trong phiên giả lập trước lượt đầu. Ca này chỉ kiểm tra giả định và đọc lại."
            md.append(info)
            body.append(f'<p class="caution">{info}</p>')
        for name, fields in describe(row):
            md.append(f"### {name}")
            body.append(f'<details open><summary>{escape(name)}</summary>')
            for key, value in fields:
                md += [f"**{key}**", "```text\n" + value + "\n```"]
                body.append(f'<h4>{escape(key)}</h4><pre>{escape(value)}</pre>')
            body.append('</details>')
        md.extend(["### Trả lời cuối cùng", "```text\n" + row["result"] + "\n```",
                   f"[Quyết định, đối số, kết quả từng bước và chi phí]({relpath(path, directory)})"])
        for event in row["events"]:
            if event["event"] == "observation" and "error" not in event["value"]:
                body.append('<details><summary>Bước ' + str(event["step"]) + ' · Dữ liệu điều phối nhận từ '
                            + escape(event["tool"]) + '</summary><pre class="raw">'
                            + escape(pretty(event["value"])) + '</pre></details>')
        body.extend(['<h3>Trả lời cuối cùng</h3>', f'<pre class="reply">{escape(row["result"])}</pre>',
                     '<details><summary>Xem toàn bộ dữ liệu và các bước chọn công cụ</summary>',
                     f'<pre class="raw">{escape(pretty(row))}</pre></details></article>'])
        articles.append("".join(body))
    html = f"""<!doctype html><html lang="vi"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f4f6f5;color:#163345;font:16px/1.55 system-ui,sans-serif}}
main{{max-width:1220px;margin:auto;padding:36px 4vw}}header{{max-width:880px;margin-bottom:32px}}
h1,h2,h3,h4,p{{margin:0 0 12px}}h1{{font-size:clamp(24px,4vw,38px);letter-spacing:-.04em}}
h2{{font-size:24px}}h3{{font-size:17px;margin-top:22px}}h4,small,.meta{{font-size:13px;color:#506575}}
.layout{{display:grid;grid-template-columns:245px minmax(0,1fr);gap:24px}}
nav{{position:sticky;top:12px;align-self:start;max-height:94vh;overflow:auto}}
a{{display:block;padding:7px;font-size:14px;color:#075958;text-decoration:none;border-radius:6px}}
a:hover,a:focus{{background:#d5edeb}}article{{background:white;padding:clamp(15px,3vw,34px);border-radius:16px;
border:1px solid #dae4e3;margin-bottom:32px;scroll-margin-top:14px}}
article:target{{border-color:#07817a}}small,.route{{color:#05605a;font-weight:650;overflow-wrap:anywhere}}
blockquote{{margin:0 0 16px;padding:12px 16px;border-left:3px solid #0a8177;background:#f4f8fc}}
details{{padding:12px 0;border-top:1px solid #e3e8e8}}summary{{cursor:pointer;font-weight:600}}
h4{{margin:16px 0 4px}}pre{{font:inherit;margin:0;white-space:pre-wrap;overflow-wrap:anywhere}}
.raw,pre:not(.reply){{font-size:14px;background:#f4f6f7;padding:12px;border-radius:8px}}
pre.raw{{font:13px/1.5 monospace;max-height:65vh;overflow:auto}}
.caution{{background:#fff0cc;padding:12px;color:#613900}}.reply{{background:#e9f7f2;border-radius:9px;padding:18px;margin-bottom:18px}}
@media(max-width:780px){{.layout{{display:block}}nav{{position:static;max-height:none;margin-bottom:24px}}}}
@media print{{nav{{display:none}}.layout{{display:block}}article{{break-before:page}}}}
</style><main><header><h1>{title}</h1><p class="route">{escape(subtitle)}</p>
<p>{notice}</p><p class="meta">{summary}</p></header><div class="layout">
<nav>{''.join(nav)}</nav><section>{''.join(articles)}</section></div></main></html>"""
    (directory / "index.html").write_text(html, encoding="utf-8")
    (directory / "results.md").write_text("\n\n".join(md) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--include", type=Path, action="append", default=[])
    args = parser.parse_args()
    build(args.directory, args.include)
