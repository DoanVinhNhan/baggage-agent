"""Run synthetic peer scenarios. Only the explicitly selected LLM uses the network."""
import argparse
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic

from flight_baggage_agent.application.orchestrators.baggage_agent import BaggageAgent
from flight_baggage_agent.application.orchestrators.baggage_assistant import AssistantSession, BaggageAssistant
from flight_baggage_agent.application.ports.partners import Endpoint, Health, Reply
from flight_baggage_agent.domain.services.packing import Piece
from flight_baggage_agent.infrastructure.llm.openrouter import OpenRouterModel
from flight_baggage_agent.interfaces.cli.retrieval import agent_backend

FIXTURE = Path(__file__).resolve().parents[2] / "tests/fixtures/messages/assistant-partners.json"
NOW = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)
QUESTION = ("Tôi bay Vietnam Airlines từ Đà Nẵng đến Hà Nội từ 2027-01-02 đến 2027-01-04, chỉ mang hành lý xách tay. "
            "Tôi chưa có lịch trình. Gợi ý đồ theo thời tiết và hoạt động dự kiến, "
            "thêm một đặc sản Hà Nội để mang về bằng máy bay. Kiểm tra giúp phần xách tay.")


class SamplePartners:
    def __init__(self, online):
        self.online = online
        self.calls = []
        self.dialogues = {}
        self.samples = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def health(self):
        return tuple(Health(endpoint=Endpoint(agent_id=s["agent_id"], capability=s["capability"]),
                            online=s["group"] in self.online, healthy=s["group"] in self.online,
                            expires_at=NOW + timedelta(seconds=30)) for s in self.samples)

    def query(self, endpoint, request):
        for sample in self.samples:
            if (sample["group"] not in self.online or sample["agent_id"] != endpoint.agent_id
                    or sample["capability"] != endpoint.capability):
                continue
            # The simulated provider owns its dialogue. The supervisor does not parse questions.
            key = (endpoint.agent_id, request.conversation_id)
            previous = self.dialogues.get(key)
            if request.reply_to != (previous.message_id if previous else None):
                raise ValueError("Tin nhắn không thuộc phiên mô phỏng.")
            text = sample["response"]
            if "ask_for_dates" in sample and not re.search(r"\d+[-/.]\d+", request.question):
                text = sample["ask_for_dates"]
            reply = Reply(endpoint=endpoint, conversation_id=request.conversation_id,
                          reply_to=request.message_id, trace_id=request.trace_id, timestamp=NOW,
                          expires_at=NOW + timedelta(hours=1), text=text, simulated=True)
            self.dialogues[key] = reply
            self.calls.append(dict(group=sample["group"], service=request.service,
                                   request=request.question, response=text))
            return reply
        raise ValueError("Không có fixture khớp.")


TRIP = ("Tôi bay Vietnam Airlines từ Đà Nẵng đến Hà Nội từ 2027-01-02 đến 2027-01-04, "
        "chỉ mang hành lý xách tay. ")
SINGLE_QUESTIONS = {
    4: TRIP + "Tôi chưa lên kế hoạch. Dựa vào hoạt động dự kiến của chuyến đi, tôi nên mang gì?",
    5: TRIP + "Tôi chưa chọn lịch tham quan Hà Nội. Gợi ý đồ cần mang theo lịch tham quan ba ngày.",
    8: "Tôi bay Vietnam Airlines từ Hà Nội về Đà Nẵng. Gợi ý một đặc sản Hà Nội làm quà "
       "và kiểm tra giúp tôi khi mang trong hành lý xách tay.",
    9: TRIP + "Tôi chưa có lịch trình. Hãy tham khảo kế hoạch du lịch để chọn đồ gọn nhẹ cho từng hoạt động.",
    10: "Có tin mới nào về quy định mang pin dự phòng trong hành lý xách tay không? "
        "Đối chiếu giúp tôi với quy định của Vietnam Airlines.",
    13: TRIP + "Dựa vào dự báo thời tiết trong ba ngày này, tôi nên mang gì?",
}
SCENARIOS = {f"one-{group}": {group} for group in SINGLE_QUESTIONS}
SCENARIOS.update(many=set(SINGLE_QUESTIONS), none=set())
DIALOGUES = {
    "direct": [
        "Tôi bay Vietnam Airlines từ Đà Nẵng đến Hà Nội. Tôi mang một viên pin dự phòng 74 Wh "
        "trong hành lý xách tay được không?",
        "Thế nếu chuyển sang ký gửi thì sao?",
    ],
    "mixed": [
        "Tôi bay Vietnam Airlines, pin dự phòng 74 Wh có ký gửi được không? "
        "Tôi cũng muốn soạn đồ theo dự báo thời tiết ở Hà Nội.",
        "Tôi ở Hà Nội từ 2027-01-02 đến 2027-01-04.",
    ],
    "chat": ["Cảm ơn bạn!"],
    "follow-up": [
        "Hỏi giúp tôi dự báo thời tiết Hà Nội để chuẩn bị quần áo đi máy bay.",
        "Tôi ở đó từ 2027-01-02 đến 2027-01-04.",
    ],
    "preloaded": [
        "Giả sử bỏ quần dài khỏi vali A thì còn gì? Chỉ xem thử, đừng sửa vali.",
        "Vali A thực tế đang có những gì?",
    ],
    "new-bag": [
        "Thêm một kiện hành lý xách tay mới tên A, nặng 5 kg, bên trong có hai áo sơ mi và một quần dài. "
        "Lưu kiện A vào danh sách hành lý của tôi, chưa cần tra quy định.",
        "Giả sử bỏ quần dài khỏi vali A thì còn gì? Chỉ xem thử, đừng sửa vali.",
        "Đọc lại danh sách đồ đã lưu trong vali A giúp tôi.",
    ],
    "inventory": [
        "Ghi giúp tôi vào vali xách tay A gồm hai áo sơ mi và một quần dài, cả vali nặng 5 kg.",
        "Giả sử bỏ quần dài thì còn đồ gì? Chỉ xem thử, đừng sửa vali.",
        "Vali A thực tế đang có những gì?",
    ],
}
SCENARIOS.update({key: set(SINGLE_QUESTIONS) for key in DIALOGUES})
SCENARIOS["follow-up"] = {13}


def scenarios(case):
    for name, groups in SCENARIOS.items():
        if case is None or name == case or (case == "one" and name.startswith("one-")):
            question = SINGLE_QUESTIONS[next(iter(groups))] if len(groups) == 1 else QUESTION
            yield name, groups, DIALOGUES[name][0] if name in DIALOGUES else question


def chat(agent, partners):
    state = AssistantSession()
    print("Đối tác mô phỏng. Đổi nhóm bằng", ", ".join("/" + k for k in SCENARIOS))
    print("Nhóm đang bật", sorted(partners.online), "· /reset xóa phiên · /exit thoát.")
    while True:
        try:
            text = input("Bạn › ").strip()
        except (EOFError, KeyboardInterrupt):
            return
        if text == "/exit":
            return
        if text == "/reset":
            state = AssistantSession()
        elif text == "/one":
            partners.online = SCENARIOS["one-13"]
            print("Nhóm online mô phỏng", sorted(partners.online))
        elif text.startswith("/") and text[1:] in SCENARIOS:
            partners.online = SCENARIOS[text[1:]]
            print("Nhóm online mô phỏng", sorted(partners.online))
        elif text:
            print(agent.ask(text, state).render())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-model", action="store_true", required=True, help="Gọi OpenRouter có tính phí.")
    parser.add_argument("--case", choices=["one", *SCENARIOS], action="append",
                        help="Mặc định chỉ chạy one-13. one chạy sáu nhóm riêng lẻ. Có thể chỉ định nhiều --case.")
    parser.add_argument("--question", help="Dùng cùng câu hỏi thay cho các câu mẫu để so sánh.")
    parser.add_argument("--chat", action="store_true")
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--report", type=Path, help="Thư mục trace JSON của các ca mẫu.")
    parser.add_argument("--compare", action="store_true", help="Dùng cùng câu mẫu với 0, 1, nhiều nhóm.")
    parser.add_argument("--pipeline", choices=("parallel", "single"), default="parallel",
                        help="Luồng xử lý của Agent gốc (mặc định: parallel).")
    parser.set_defaults(backend="bm25")
    args = parser.parse_args()
    if args.report and (args.chat or args.question):
        parser.error("Chỉ ghi trace cho dữ liệu mẫu.")
    library = agent_backend(args)
    selected = args.case or ["one-13"]
    if args.chat and selected[0] in (None, "one"):
        selected = ["one-13"]
    if args.report:
        args.report.mkdir(exist_ok=True, parents=True)

    def run(case_data):
        name, online, sample_question = case_data
        questions = DIALOGUES.get(name, [sample_question])
        if args.compare:
            name, questions = "compare-" + name, [QUESTION]
        if args.question:
            questions = [args.question]
        partners = SamplePartners(online)
        model, planner = OpenRouterModel.from_env(), OpenRouterModel.from_env()
        events = []

        def trace(event):
            if event.get("stage") == "inventory" and "results" in event:
                events.append(dict(event="inventory", calls=event["calls"], results=event["results"]))

        core = BaggageAgent(model, library, strict=True, pipeline=args.pipeline,
                            max_requests=6 if args.pipeline == "single" else None,
                            trace=trace if args.report and name in ("inventory", "new-bag") else None)
        agent = BaggageAssistant(core, planner, partners, clock=lambda: NOW,
                                 observe=events.append if args.report else None)
        if args.chat:
            return chat(agent, partners)
        state = AssistantSession()
        if name == "preloaded":
            state.core.pieces = (Piece(name="A", baggage_type="cabin", weight_kg=5,
                                       items=("hai áo sơ mi", "một quần dài")),)
        for i, question in enumerate(questions, 1):
            events.clear()
            partners.calls.clear()
            usage = []

            def record(response):
                if response.is_success:
                    body = response.json()
                    usage.append(dict(model=body.get("model"), cost=(body.get("usage") or {}).get("cost")))
                else:
                    usage.append(dict(status=response.status_code))

            model.on_response = planner.on_response = record
            start = monotonic()
            before = (planner.requests_sent, model.requests_sent, planner.total_tokens + model.total_tokens)
            result = agent.ask(question, state)
            requests = dict(supervisor=planner.requests_sent-before[0], core=model.requests_sent-before[1])
            row = dict(case=name, turn=i, pipeline=core.pipeline, model=model.model, question=question,
                       online=sorted(online), calls=partners.calls, requests=requests,
                       tokens=planner.total_tokens + model.total_tokens - before[2], usage=usage,
                       seconds=round(monotonic()-start, 2), events=events,
                       kind=result.answer.kind if result.answer else None, result=result.render())
            if args.report:
                row["state"] = dict(revision=state.revision,
                                    conversations={key: v.conversation_id
                                                   for key, v in state.conversations.items()},
                                    pieces=[p.model_dump(mode="json", exclude_none=True)
                                            for p in state.core.pieces])
            raw = json.dumps(row, ensure_ascii=False, indent=2 if args.report else None)
            if args.report:
                (args.report / f"{name}-{i}.json").write_text(raw + "\n", encoding="utf-8")
                print(name, i, requests, row["kind"], row["seconds"], flush=True)
            else:
                print(raw, flush=True)

    cases = {entry[0]: entry for case in selected for entry in scenarios(case)
             if not args.compare or entry[0] not in DIALOGUES}
    if not cases:
        parser.error("Chọn ca 0, 1 hoặc nhiều nhóm cho --compare.")
    cases = list(cases.values())
    if args.chat:
        return run(cases[0])
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        list(pool.map(run, cases))


if __name__ == "__main__":
    main()
