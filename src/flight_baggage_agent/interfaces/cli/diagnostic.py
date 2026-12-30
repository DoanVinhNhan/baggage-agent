"""Readable, per-turn diagnostics from observable events. Never print provider state."""

import sys
from time import monotonic

LABELS = {
    "conversation": "Hội thoại",
    "inventory": "Thao tác hành lý",
    "generalize": "Chọn Ontology và tổng quát hóa",
    "plan": "Lập kế hoạch tra cứu",
    "lookup": "Tra cứu",
    "filter": "Lọc đoạn tài liệu",
    "evidence": "Liệt kê căn cứ và điều kiện",
    "review": "Đánh giá và gộp",
    "review_response": "Đánh giá và trả lời",
    "response": "Phản hồi",
}


def refs(values):
    return " ".join(f"[{ref}]" for ref in values) or "không có đoạn"


class Diagnostic:
    def __init__(self, stream=None):
        self.stream = stream or sys.stderr
        self.started = monotonic()
        self.stage = "Khởi tạo"
        self.shown = set()

    def line(self, text):
        print(text, file=self.stream, flush=True)

    def begin(self, question, pipeline, model, budget):
        self.started = monotonic()
        self.shown.clear()
        self.stage = "Khởi tạo"
        limit = "không giới hạn lượt sinh" if budget is None else f"tối đa {budget} lượt"
        self.line(f"\n=== {pipeline} · {model} · {limit} ===")
        self.line(f"Hành khách › {question}")

    def passages(self, data):
        for row in data.get("candidates", ()):
            if ("summary", row["ref"]) not in self.shown:
                self.shown.add(("summary", row["ref"]))
                self.line(f"  [{row['ref']}] {row['source']} · {row['summary']}")
        for data_row in (*data.get("documents", ()), *data.get("sections", ())):
            self.passages(data_row)
        if "topics" in data:
            for topic in data["topics"]:
                self.line("  Ontology · " + " › ".join(topic["path"]))
                for question in topic["questions"]:
                    self.line("    Gợi ý · " + question)
            if not data["topics"]:
                self.line("  Ontology · Chưa tìm được nhóm phù hợp")
        elif data.get("navigation_only"):
            self.line(f"  [{data['ref']}] {data['title']} · {data['summary']}")
            for row in data.get("outline", ()):
                self.line(f"  [{row['ref']}] {row['title']}")
            for row in data.get("chunks", ()):
                self.line(f"  [{row['ref']}] {row['summary']}")
        for key in ("matches", "passages", "neighbours"):
            for row in data.get(key, []):
                if not row.get("text") or row["ref"] in self.shown:
                    continue
                self.shown.add(row["ref"])
                name = row.get("source") or " · ".join(
                    row[k] for k in ("title", "locator", "version", "chunk_id") if row.get(k)
                )
                self.line(f"  [{row['ref']}] {name}")
                self.line("  " + " ".join(row["text"].split()))
                for side, label in (("previous", "Trước"), ("next", "Sau")):
                    if side in row:
                        item = row[side]
                        self.line(f"    {label} [{item['ref']}] {item['summary']}")
        if data.get("notice") or data.get("error"):
            self.line("  " + str(data.get("error") or data["notice"]))

    def search(self, rows):
        for row in rows:
            origin = row.get("origin", "agent")
            self.line(f"  Đã tìm · {origin} · {row['mode']} · {row['query']} → {refs(row['refs'])}")
            if row.get("fallback_reason"):
                self.line(f"  Dự phòng · {row['fallback_reason']}")

    def __call__(self, event):
        if "image_counts" in event:
            *prior, current = event["image_counts"]
            self.line(f"  Ảnh · {current} mới · {sum(prior)} trong lịch sử")
        stage = event.get("stage")
        if stage == "single_plan":
            general, specific = event["questions"]
            self.line("  Theo nhóm · " + general)
            self.line("  Cụ thể · " + specific)
        if event.get("recovery"):
            self.line(f"  Khôi phục · {LABELS.get(stage, stage)} · {event['recovery']}")
        if "request" in event:
            self.stage = LABELS.get(stage, "Trả lời" if event.get("tool_choice") == "none" else "Agent")
            branch = ""
            if event.get("issues"):
                branch = f" · vòng {event['wave']} · nhánh {event['issues']}"
            elapsed = monotonic() - self.started
            self.line(f"\n+{elapsed:.1f}s · Lượt {event['request']} · {self.stage}{branch}")
            data = event["input"]
            if isinstance(data, list):
                for result in data:
                    self.passages(result)
            else:
                self.passages(data)
                if stage == "filter" and data.get("selection_hint"):
                    self.line("  " + data["selection_hint"])
                if stage == "plan":
                    for index, issue in data["issues"].items():
                        self.line(f"  Vấn đề {index} · Nhóm và vật phẩm · {issue['question']}")
                        if issue.get("quote"):
                            self.line(f"    Lời khách · {issue['quote']}")
                        for path in issue["paths"]:
                            self.line("    " + " › ".join(path))
                        for question in issue["suggestions"]:
                            self.line(f"    Gợi ý Doc2Query · {question}")
                if stage in ("review", "review_response", "response"):
                    self.line("  Đoạn gốc · " + refs(p["ref"] for p in data.get("passages", [])))
        if stage == "research":
            self.line(f"  Tra cứu chung · {event['questions']} câu sau lọc trùng · vấn đề {event['issues']}")
        if stage == "lookup_start":
            self.stage = "Tra cứu"
            self.line(f"  Đang tra cứu vấn đề {event['issue']}")
            for label, question in zip(("Theo nhóm", "Cụ thể"), event["questions"]):
                self.line(f"    {label} · {question}")
        if stage == "filter" and "unresolved_ref" in event:
            self.line(f"  Vấn đề {event['issue']} · không tìm thấy mã {event['unresolved_ref']}")
        if stage == "filter" and "kept" in event:
            kept = event["kept"]
            source = "bổ sung" if event["supplement"] else "ban đầu"
            self.line(f"  Nhánh {event['issues']} · lọc {source} · "
                      f"giữ {len(kept)}/{event['total']} · {refs(kept)}")
            for issue, chosen in event.get("kept_by_issue", {}).items():
                self.line(f"    Vấn đề {issue} · giữ {len(chosen)} · {refs(chosen)}")
        if stage == "selection":
            result = event["result"]
            mapping = ", ".join(f"{r['ref']} → {r.get('citation', '')}" for r in result["matches"]
                                if "text" in r)
            self.line(f"  Nhánh {event['issues']} chọn · " + (mapping or "không có đoạn"))
            if result.get("skipped_candidates"):
                self.line("  Vượt giới hạn ngữ cảnh · " + refs(result["skipped_candidates"]))
            self.passages(result)
        if stage in ("reading", "supplement"):
            self.search(event.get("searches", ()))
            if event.get("offered"):
                self.line(f"  Nhánh {event['issues']} tìm thêm · " + refs(event["offered"]))
            if event["delivered"]:
                self.line(f"  Nhánh {event['issues']} nhận thêm · " + refs(event["delivered"]))
        if stage == "merge_input":
            self.line("  Có thể mở lại nhánh" if event["retry"] else "  Không còn vòng nghiên cứu thêm")
        if stage == "lookup":
            self.stage = "Tra cứu"
            self.line(f"  Vòng {event['wave']} · vấn đề {event['issue']}")
            filters = {k: v for k, v in event["search"].items() if k != "questions"}
            if filters:
                self.line("  " + " · ".join(f"{k}={v}" for k, v in filters.items()))
            self.search(event["searches"])
            self.line(f"  Ứng viên · {event['result'].get('available', 0)} · " + refs(event["offered"]))
            self.passages(event["result"])
        if stage == "conversation" and "route" in event:
            self.line(f"  {event['route']} · {event['focus']}")
        if "finding" in event:
            label = "Thông báo hệ thống" if "stopped" in event else "Căn cứ và điều kiện"
            self.line(f"  Nhánh {event['issues']} · {label}")
            self.line(event["finding"])
        if "stopped" in event:
            self.line(f"  Nhánh {event['issues']} dừng · {event['stopped']}")
            if event.get("skipped"):
                self.line("  Bỏ qua · " + ", ".join(event["skipped"]))
        if "synthesis" in event:
            label = "Cần bổ sung" if stage == "review_response" else "Tổng hợp"
            self.line(f"  {label} · {event['synthesis']}")
            for gap in event["revisit"]:
                self.line(f"  Cần xem lại {gap['issue']} · " + " / ".join(gap["questions"]))
        if "calls" in event:
            if event.get("issues"):
                self.line(f"  Nhánh {event['issues']} yêu cầu")
            for call in event["calls"]:
                args = " · ".join(f"{k}={v}" for k, v in call["args"].items())
                self.line(f"  {call['name']} · {args}")
        if event.get("error"):
            self.line("  " + event["error"])

    def end(self, stats, *, failed=False):
        cost = stats.get("cost_usd")
        self.line(
            f"\n{'Dừng ở ' + self.stage if failed else 'Hoàn tất'} · {stats['seconds']:.2f}s · "
            f"{stats['generation_requests']} lượt sinh · {stats['tokens']} token · "
            f"{stats['embedding_requests']} lượt embedding"
        )
        if failed:
            self.line("  Chưa xác nhận đủ chi phí của lượt lỗi.")
        elif cost is not None:
            self.line(f"  Sinh văn bản ${cost:.6f} · embedding ${stats['embedding_cost_usd']:.6f}")
