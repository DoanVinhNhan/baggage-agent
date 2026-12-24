"""Deterministic concurrency, evidence isolation and fan-in without an API key."""

import json
from threading import Barrier, Lock

import pytest

from flight_baggage_agent.application.orchestrators.baggage_agent import BaggageAgent, Session
from flight_baggage_agent.application.ports.agent import Call, Topic
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.application.ports.retriever import ResearchBatch, SearchOptions, SearchResponse
from flight_baggage_agent.domain.models.evidence import Evidence

TEXT = "Mình mang bánh mì lên để ăn được không?"
GENERAL = ["Có được xách tay thực phẩm?", "Được dùng thức ăn tự mang trên chuyến bay?"]
SPECIFIC = ["Bánh mì xách tay được không?", "Ăn bánh mì trên máy bay được không?"]


def sample(key):
    return Evidence(
        evidence_id=key, source_id="alpha", chunk_id=key, title="Điều kiện mẫu",
        publisher="Test", version="1", locator="Trang 1", effective_status="active",
        verification_status="verified", authority_tier=2, public_for_llm=True,
        baggage_scope="both", excerpt="Trích đoạn " + key,
    )


class Store:
    def __init__(self):
        self.batch = []

    def topics(self):
        return (Topic(("Đồ ăn",)), Topic(("Đồ ăn", "Bánh mì"), ("Câu gợi ý",)),
                Topic(("Ăn trên chuyến bay",)))

    def search_many(self, queries, options):
        self.batch.append(queries)
        return ResearchBatch(results=tuple(
            (q, SearchResponse(hits=(sample("A"), sample("B")), retrieval_mode="hybrid"))
            for q in queries
        ))

    def neighbours(self, chunk_id):
        return (sample("A"), sample("C"))

    def read_document(self, chunk_id, **kwargs):
        return (sample(chunk_id),)

    def read_summary(self, chunk_id):
        return {"summary": "Chỉ để định hướng"}


class Script:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.logs = []
        self.lock = Lock()
        self.starts = 0

    def start(self, instructions, functions, *, history):
        self.starts += 1
        return Stage(self, instructions, functions, history=history)


class Stage:
    def __init__(self, model, instructions, functions, *, history):
        self.model = model
        self.instructions = instructions
        self.history = history
        self.functions = functions
        self.reply = next(model.replies)

    def fork(self, instructions, functions, *, history):
        return Stage(self.model, instructions, functions, history=history)

    def set_functions(self, functions):
        self.functions = functions

    def step(self, question, results, *, tool_choice):
        data = json.loads(question) if question is not None else results
        with self.model.lock:
            self.model.logs.append((self, data, tool_choice))
        value = self.reply(data) if callable(self.reply) else self.reply
        if isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False)
        return value


def prefix(count=2):
    return (
        {"route": "research", "focus": "Mang đồ ăn và dùng trên chuyến bay"},
        {"issues": [{"question": q, "nodes": [2, 3, 999]} for q in GENERAL[:count]]},
        {"searches": [{"questions": [q], "carrier": "VJ", "flight_date": "2026-12-12"}
                      for q in SPECIFIC[:count]]},
    )


def agent(model, store=None, **kwargs):
    return BaggageAgent(
        model, store or Store(), pipeline="parallel", search_options=SearchOptions.profile("v4"),
        top_k=1, strict=kwargs.pop("strict", False), **kwargs,
    )


def test_parallel_shared_hit_is_visible_per_reader_and_once_in_merge():
    barrier = Barrier(2, timeout=5)

    def read(data):
        barrier.wait()
        assert len(data["issues"]) == 1
        issue = next(iter(data["issues"].values()))
        assert issue["paths"] == [["Đồ ăn", "Bánh mì"], ["Ăn trên chuyến bay"]]
        assert issue["result"]["matches"][0]["text"] == "Trích đoạn A"
        return "Nhận định [S1]."

    model = Script(*prefix(), read, read, {"synthesis": "Gộp [S1]."}, "Kết quả [S1].")
    store = Store()
    session = Session(history=[("Tôi đi Vietjet", "Bạn mang gì?")])
    answer = agent(model, store, compact_results=True).ask(TEXT, session)
    assert answer.requests == len(model.logs) == 7 and model.starts == 1
    assert list(answer.citations) == ["S1"]
    assert [q.query_text for batch in store.batch for q in batch] == [
        TEXT, GENERAL[0], SPECIFIC[0], GENERAL[1], SPECIFIC[1]
    ]
    assert all(q.flight_date is None and q.carrier == "VJ" for b in store.batch for q in b)
    assert "  2 Bánh mì" in model.logs[1][0].instructions
    assert "Câu gợi ý" in str(model.logs[2][1])
    for chat, data, _ in model.logs[-2:]:
        assert len(data["passages"]) == 1 and "documents" not in data
        assert "Câu gợi ý" not in str(data) and "Chỉ để định hướng" not in str(data)
        assert chat.history == (("Tôi đi Vietjet", "Bạn mang gì?"),)
    last, payload, choice = model.logs[-1]
    assert not last.functions and choice == "none" and "research" not in last.instructions
    assert payload["assessment"] == "Gộp [S1]."
    assert session.history[-1] == (TEXT, answer.text)


def test_selective_second_wave_reuses_previous_merge_and_cites_original():
    store = Store()
    model = Script(
        *prefix(), "Một [S1].", "Hai [S1].",
        {"synthesis": "Thiếu ngoại lệ", "revisit": [
            {"issue": 2, "question": "Có ngoại lệ nào khi dùng thức ăn?"},
            {"issue": 21, "question": "Không tồn tại?"},
        ]},
        "Hai bổ sung [S1].", {"synthesis": "Hoàn tất [S1]."},
        {"answer": "Trả lời [S1].", "kind": "policy"},
    )
    result = agent(model, store, strict=True).ask(TEXT)
    assert result.requests == 9 and result.kind == "policy"
    assert len(store.batch) == 3 and len(store.batch[-1]) == 1
    assert store.batch[-1][0].query_text == "Có ngoại lệ nào khi dùng thức ăn?"
    reopened = model.logs[-3][1]
    assert list(reopened["issues"]) == ["2"]
    assert reopened["previous_review"] == "Thiếu ngoại lệ"
    assert str(reopened).count("Trích đoạn A") == 1
    assert reopened["passages"][0]["ref"] == "S1"
    assert "Trích đoạn B" in str(reopened["issues"])
    merged = model.logs[-2][1]["issues"]
    assert merged["1"]["finding"] == "Một [S1]."
    assert merged["2"]["finding"] == "Hai bổ sung [S1]."


def test_branch_tools_are_read_only_and_receive_only_fresh_passages():
    def read(data):
        if isinstance(data, dict):
            return [Call("read_document", {"ref": "S1"}), Call("read_summary", {"ref": "S22"}),
                    Call("update_baggage", {"name": "Túi", "baggage_type": "cabin"})]
        assert [r["text"] for r in data[0]["neighbours"]] == ["Trích đoạn C"]
        assert "error" in data[1] and "error" in data[2]
        return "Đọc thêm [S2]."

    model = Script(*prefix(1), read, {"synthesis": "Đã kiểm tra."}, "Kết luận [S2].")
    session = Session()
    result = agent(model).ask(TEXT, session)
    assert result.requests == 7 and result.citations["S2"].chunk_id == "C"
    assert session.pieces == ()
    assert [p["ref"] for p in model.logs[-1][1]["passages"]] == ["S1", "S2"]


@pytest.mark.parametrize("route", ["urgent", "clarify", "direct"])
def test_dialogue_can_finish_without_research(route):
    model = Script({"route": route, "focus": "Cần làm rõ"}, "Bạn mang gì?")
    store = Store()
    result = agent(model, store).ask("PNR ABC123, cái này được chứ?")
    assert result.requests == 2 and not store.batch
    assert all("ABC123" not in str(data) for _, data, _ in model.logs)


def test_minimum_budget_groups_both_issues_and_always_reserves_response():
    model = Script(*prefix(), "Cả hai [S1].", {"synthesis": "Chưa đủ", "revisit": [
        {"issue": 1, "question": "Xem thêm?"}
    ]}, "Chưa đủ.")
    result = agent(model, max_requests=6).ask(TEXT)
    assert result.requests == 6
    chat, data, _ = model.logs[3]
    assert list(data["issues"]) == ["1", "2"] and not chat.functions
    assert str(data).count("Trích đoạn A") == 1
    assert model.logs[-1][2] == "none"


def test_error_in_one_reader_does_not_discard_other_evidence():
    def unavailable(data):
        raise ModelError("sensitive response")

    model = Script(*prefix(), unavailable, "Ngoài phạm vi [S300].",
                   {"synthesis": "Cần thêm thông tin."}, "Đã xác minh một phần [S1].")
    result = agent(model).ask(TEXT)
    inputs = str(model.logs[-2][1])
    assert "sensitive response" not in inputs and "[S300]" not in inputs
    assert "Trích đoạn A" in inputs and "S1" in result.citations


def test_failure_does_not_change_history_or_commit_partial_inventory():
    calls = iter([[Call("update_baggage", {"name": "Túi", "baggage_type": "cabin"})],
                  {"route": "direct", "focus": "Túi"}])
    model = Script(lambda data: next(calls), {"answer": "Sai [S42].", "kind": "policy"})
    session = Session()
    with pytest.raises(ValueError, match="Chỉ dẫn"):
        agent(model, strict=True).ask(TEXT, session)
    assert not session.history and not session.pieces and session.memory.serial == 0


def test_one_turn_history_and_recalled_evidence_survive_new_forks():
    session = Session()
    model = Script(*prefix(1), "A [S1].", {"synthesis": "A [S1]."}, "A [S1].",
                   {"route": "direct", "focus": "Đọc lại"}, "A [S1].")
    runner = agent(model)
    runner.ask(TEXT, session)
    second = runner.ask("Nói lại giúp mình.", session)
    assert second.citations["S1"].chunk_id == "A" and model.starts == 2
    assert model.logs[-1][0].history == ((TEXT, "A [S1]."),)
    assert len(model.logs[-1][1]["passages"]) == 1


@pytest.mark.parametrize("budget", [6, 7, 8, 9, 12])
def test_greedy_workers_cannot_spend_review_and_response_budget(budget):
    def worker(data):
        return [Call("read_document", {"ref": "S1"})]

    readers = [worker] * min(2, budget - 5)
    model = Script(*prefix(), *readers, {"synthesis": "Vẫn còn nguồn [S1]."}, "Đã xem [S1].")
    answer = agent(model, max_requests=budget).ask(TEXT)
    assert len(model.logs) == answer.requests == budget
    assert model.logs[-1][2] == "none"
    assert "issues" in model.logs[-2][1] and "S1" in answer.citations


def test_invalid_plan_cannot_be_applied_to_wrong_issue():
    model = Script(*prefix()[:2], {"searches": [{"questions": ["Câu khác?"]}]})
    store = Store()
    with pytest.raises(ModelError, match="không khớp"):
        agent(model, store).ask(TEXT)
    assert not store.batch


@pytest.mark.parametrize("kwargs", [
    {"max_requests": 5}, {"max_requests": 25}, {"search_tool": "search_knowledge"},
    {"web": object()},
])
def test_invalid_settings_rejected_before_any_provider_calls(kwargs):
    model = Script()
    with pytest.raises(ValueError):
        agent(model, **kwargs)
    assert model.starts == 0


def test_diagnostic_links_ontology_to_search_and_prints_shared_text_once():
    from io import StringIO

    from flight_baggage_agent.interfaces.cli.agent import clean_trace
    from flight_baggage_agent.interfaces.cli.diagnostic import Diagnostic

    buffer = StringIO()
    report = Diagnostic(buffer)
    report.begin(TEXT, "parallel", "test", 12)
    model = Script(*prefix(), "Một [S1].", "Hai [S1].", {"synthesis": "Gộp [S1]."}, "Xong.")
    agent(model, trace=lambda event: report(clean_trace(event))).ask(TEXT)
    text = buffer.getvalue()
    assert "Đồ ăn › Bánh mì" in text and "Doc2Query · Câu gợi ý" in text
    assert text.count("Cấp cho nhánh · [S1]") == 2
    assert text.count("Trích đoạn A") == 1 and "Gộp [S1]." in text
    assert "Một [S1]." in text and "Hai [S1]." in text
    assert "flight_date" not in text and "carrier=VJ" in text
    assert "user · hybrid" in text and "Đánh giá và gộp" in text


def test_diagnostic_explains_why_branch_has_no_finding():
    from io import StringIO

    from flight_baggage_agent.interfaces.cli.diagnostic import Diagnostic

    buffer = StringIO()
    model = Script(*prefix(1), [Call("read_document", {"ref": "S1"})],
                   {"synthesis": "Thiếu căn cứ."}, "Cần làm rõ.")
    agent(model, max_requests=6, trace=Diagnostic(buffer)).ask(TEXT)
    text = buffer.getvalue()
    assert "Hết lượt dành cho nhánh" in text
    assert "Bỏ qua · read_document" in text and "Không còn vòng nghiên cứu thêm" in text
