"""Readable, per-turn diagnostics from observable events. Never print provider state."""

import sys
from time import monotonic

LABELS = {
    "conversation": "Hội thoại",
    "generalize": "Chọn Ontology và tổng quát hóa",
    "plan": "Lập kế hoạch tra cứu",
    "lookup": "Tra cứu",
    "evidence": "Đối chiếu",
    "review": "Đánh giá và gộp",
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
        self.line(f"\n=== {pipeline} · {model} · tối đa {budget} lượt ===")
        self.line(f"Hành khách › {question}")

    def passages(self, data):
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
        if data.get("notice") or data.get("error"):
            self.line("  " + str(data.get("error") or data["notice"]))

    def search(self, rows):
        for row in rows:
            origin = row.get("origin", "agent")
            self.line(f"  {origin} · {row['mode']} · {row['query']} → {refs(row['refs'])}")
            if row.get("fallback_reason"):
                self.line(f"  Dự phòng · {row['fallback_reason']}")

    def __call__(self, event):
        stage = event.get("stage")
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
                if stage == "plan":
                    for index, issue in data["issues"].items():
                        self.line(f"  Vấn đề {index} · {issue['question']}")
                        for path in issue["paths"]:
                            self.line("    " + " › ".join(path))
                        for question in issue["suggestions"]:
                            self.line(f"    Doc2Query · {question}")
                if stage in ("review", "response"):
                    self.line("  Đoạn gốc · " + refs(p["ref"] for p in data.get("passages", [])))
        if stage == "lookup_start":
            self.stage = "Tra cứu"
            self.line(f"  Đang tra cứu vấn đề {event['issue']} · " + " / ".join(event["questions"]))
        if stage == "supplement":
            self.search(event["searches"])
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
            self.line("  Cấp cho nhánh · " + refs(event["delivered"]))
            self.passages(event["result"])
        if stage == "conversation" and "route" in event:
            self.line(f"  {event['route']} · {event['focus']}")
        if "finding" in event:
            self.line(f"  Nhánh {event['issues']} · {event['finding']}")
        if "stopped" in event:
            self.line(f"  Nhánh {event['issues']} dừng · {event['stopped']}")
            if event.get("skipped"):
                self.line("  Bỏ qua · " + ", ".join(event["skipped"]))
        if "synthesis" in event:
            self.line(f"  Tổng hợp · {event['synthesis']}")
            for gap in event["revisit"]:
                self.line(f"  Cần xem lại {gap['issue']} · {gap['question']}")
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
