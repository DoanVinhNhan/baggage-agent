"""Deterministic concurrency, evidence isolation and fan-in without an API key."""

import json
from threading import Barrier, Lock

import pytest

from flight_baggage_agent.application.orchestrators.baggage_agent import BaggageAgent, Session
from flight_baggage_agent.application.orchestrators.parallel_research import FILTER_PROMPT, selection_hint
from flight_baggage_agent.application.ports.agent import Call, Topic
from flight_baggage_agent.application.ports.language_model import InvalidExtraction, ModelError
from flight_baggage_agent.application.ports.retriever import GuideMatch, ResearchBatch, SearchOptions, SearchResponse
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
        self.codes = {"D": {"alpha": "D1"}, "H": {}, "C": {}}

    def reference(self, kind, key):
        ids = self.codes[kind]
        return ids.setdefault(key, f"{kind}{len(ids)+1}")

    def chunk_info(self, chunk_id):
        return {"summary": "Tóm tắt " + chunk_id}

    def topics(self):
        return (Topic(("Đồ ăn",)), Topic(("Đồ ăn", "Bánh mì"), ("Câu gợi ý",)),
                Topic(("Ăn trên chuyến bay",)))

    def search_many(self, queries, options):
        self.batch.append(queries)
        return ResearchBatch(results=tuple(
            (q, SearchResponse(hits=(sample("A"), sample("B")), retrieval_mode="hybrid",
                               navigation={k: self.chunk_info(k) for k in "AB"}))
            for q in queries
        ))

    def neighbours(self, chunk_id):
        return {}

    def read_document(self, chunk_id, **kwargs):
        return (sample(chunk_id),)

    def read_summary(self, chunk_id):
        return {"summary": "Chỉ để định hướng"}

    def read_outline(self, chunk_id):
        raise ValueError("Không có mục lục")


class SharedSections(Store):
    sections = {"one": "AB", "two": "BC", "three": "AB"}

    def search_many(self, queries, options):
        result = SearchResponse(
            hits=(sample("A"), sample("B")), retrieval_mode="hybrid",
            navigation={"A": {**self.chunk_info("A"), "section_id": "one", "section_title": "one",
                              "section_summary": "Mục một"}, "B": self.chunk_info("B")},
        )
        return ResearchBatch(results=tuple((q, result) for q in queries))

    def read_outline(self, chunk_id):
        return [dict(title=k, section_id=k, current=k == "one", page_start=1, page_end=2)
                for k in self.sections]

    def neighbours(self, chunk_id):
        return {}

    def read_document(self, chunk_id, *, section_id=None, **kwargs):
        return tuple(sample(key) for key in self.sections.get(section_id, chunk_id))


class Script:
    def __init__(self, *replies, filters=()):
        self.replies = iter(replies)
        self.filters = iter(filters)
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
        if instructions == FILTER_PROMPT:
            self.reply = next(model.filters, keep_all)
        else:
            self.reply = next(model.replies)

    def fork(self, instructions, functions, *, history):
        return Stage(self.model, instructions, functions, history=history)

    def set_functions(self, functions):
        self.functions = functions

    def map_tool_results(self, project):
        pass

    def step(self, question, results, *, tool_choice, json_output=False):
        assert json_output == (self.instructions == FILTER_PROMPT)
        data = json.loads(question) if question is not None else results
        with self.model.lock:
            self.model.logs.append((self, data, tool_choice))
        value = self.reply(data) if callable(self.reply) else self.reply
        if isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False)
        return value


def keep_all(data):
    return {"keep": {
        i: [row["ref"] for row in data["candidates"] if int(i) in row["issues"]]
        for i in data["issues"]
    }}


def prefix(count=2):
    return (
        {"route": "research", "focus": "Mang đồ ăn và dùng trên chuyến bay"},
        {"issues": [{"question": q, "quote": quote, "nodes": [2, 3, 999]}
                    for q, quote in zip(GENERAL[:count], ["mang bánh mì", "để ăn"])]},
        {"searches": [{"questions": [GENERAL[i], q], "carrier": "VJ", "flight_date": "2026-12-12"}
                      for i, q in enumerate(SPECIFIC[:count])]},
    )


def choose(note, *refs):
    def step(data):
        if isinstance(data, dict):
            return [Call("read", {"refs": list(refs or ["C1"])})]
        assert data[0]["matches"]
        return note
    return step


def agent(model, store=None, **kwargs):
    return BaggageAgent(
        model, store or Store(), pipeline="parallel", search_options=SearchOptions.profile("v4"),
        top_k=1, strict=kwargs.pop("strict", False), **kwargs,
    )


@pytest.mark.parametrize("total,low,high", [
    (99, 5, 10), (100, 5, 20), (199, 5, 20), (200, 10, 25), (299, 10, 25), (300, 15, 30),
])
def test_selection_hint_boundaries(total, low, high):
    hint = selection_hint(total)
    assert f"Có {total} mã" in hint
    assert f"từ {low} đến dưới {high} mã" in hint


def test_parallel_shared_hit_is_visible_per_reader_and_once_in_merge():
    barrier = Barrier(2, timeout=5)

    def read(data):
        barrier.wait()
        if isinstance(data, list):
            assert data[0]["matches"][0]["text"] == "Trích đoạn A"
            return "Nhận định [D1, tr. 1]."
        assert len(data["issues"]) == 1
        issue = next(iter(data["issues"].values()))
        assert issue["paths"] == [["Đồ ăn", "Bánh mì"], ["Ăn trên chuyến bay"]]
        assert issue["result"]["candidates"][0]["summary"] == "Tóm tắt A"
        return [Call("read", {"refs": ["C1"]})]

    model = Script(*prefix(), read, read, "Kết quả [D1, tr. 1].")
    store = Store()
    session = Session(history=[("Tôi đi Vietjet", "Bạn mang gì?")])
    answer = agent(model, store, compact_results=True).ask(TEXT, session)
    assert answer.requests == len(model.logs) == 9 and model.starts == 1
    assert len(store.batch) == 1 and answer.actions.count("research") == 1
    assert [c["issues"] for c in model.logs[3][1]["candidates"]] == [[1, 2], [1, 2]]
    assert model.logs[3][1]["selection_hint"] == selection_hint(2)
    assert list(answer.citations) == ["D1, tr. 1"]
    assert [q.query_text for batch in store.batch for q in batch] == [
        TEXT, GENERAL[0], SPECIFIC[0], GENERAL[1], SPECIFIC[1]
    ]
    assert all(q.flight_date is None and q.carrier == "VJ" for b in store.batch for q in b)
    assert "  2 Bánh mì" in model.logs[1][0].instructions
    instructions = model.logs[1][0].instructions
    assert "nhóm (vật phẩm cụ thể)" in instructions
    assert "Cấm ngoại suy" in instructions and "Mỗi nghiệp vụ độc lập" in instructions
    assert "focus" not in model.logs[1][1]
    assert "hai câu hỏi độc lập" in model.logs[2][0].instructions
    for screening, _, _ in model.logs[3:4]:
        assert screening.instructions == FILTER_PROMPT and not screening.functions
    for reader, _, _ in model.logs[4:8]:
        assert "mỗi dòng một căn cứ" in reader.instructions
        assert "phạm vi, điều kiện và ngoại lệ" in reader.instructions
        assert "Không kết luận cho trường hợp của khách" in reader.instructions
        assert "Tự kết luận" not in reader.instructions
    assert "Câu gợi ý" in str(model.logs[2][1])
    last, payload, choice = model.logs[-1]
    assert len(payload["passages"]) == 1 and "documents" not in payload
    assert payload["passages"][0]["begin"] == r"<\beginchunk{C1}>"
    assert payload["passages"][0]["end"] == "</endchunk{C1}>"
    assert "Trích đoạn B" not in str(payload)
    assert "Câu gợi ý" not in str(payload) and "Chỉ để định hướng" not in str(payload)
    assert last.history == (("Tôi đi Vietjet", "Bạn mang gì?"),)
    assert not last.functions and choice == "auto" and "research" not in last.instructions
    assert "Tự kết luận cho từng ý" in last.instructions
    assert "read" not in last.instructions
    assert "assessment" not in payload and payload["question"] == TEXT
    assert payload["issues"] == {
        str(i): {"question": question, "finding": "Nhận định [D1, tr. 1]."}
        for i, question in enumerate(GENERAL, 1)
    }
    assert answer.text == "Kết quả [D1, tr. 1]."
    assert session.history[-1] == (TEXT, answer.text)


@pytest.mark.parametrize("strict", [True, False])
def test_review_cannot_reopen_research_or_leak_revisit_even_without_limit(strict):
    store = Store()
    events = []
    model = Script(
        *prefix(), choose("Một [D1, tr. 1]."), choose("Hai [D1, tr. 1]."),
        {"synthesis": "Thiếu ngoại lệ", "revisit": [
            {"issue": 2, "questions": ["Có ngoại lệ nào khi dùng thức ăn?", "Ngoại lệ với bánh mì?"]},
        ]},
        {"answer": "Trả lời [D1, tr. 1].", "kind": "policy"},
    )
    result = agent(model, store, strict=strict, no_request_limit=True, trace=events.append).ask(TEXT)
    assert len(store.batch) == 1 and result.actions.count("research") == 1
    assert [e["issue"] for e in events if e["stage"] == "lookup"] == [1, 2]
    assert all(e.get("wave", 1) == 1 for e in events)
    assert model.logs[-1][1] == model.logs[-2][1]
    for chat, data, _ in model.logs[-2:]:
        assert not chat.functions and "revisit" not in chat.instructions
        assert [row["finding"] for row in data["issues"].values()] == ["Một [D1, tr. 1].", "Hai [D1, tr. 1]."]
        assert [row["ref"] for row in data["passages"]] == ["C1"]
    assert result.text == "Trả lời [D1, tr. 1]."


def test_unexpected_revisit_at_limit_is_never_a_draft_or_an_extra_request():
    model = Script(*prefix(1), choose("Căn cứ [D1, tr. 1]."), {
        "synthesis": "Còn thiếu", "revisit": [{"issue": 1, "questions": ["A?", "B?"]}],
    })
    session = Session()
    with pytest.raises(InvalidExtraction):
        agent(model, max_requests=6).ask(TEXT, session)
    assert len(model.logs) == 6 and not session.history


def test_combined_strict_response_still_checks_citation_ids():
    model = Script(*prefix(1), choose("Điều kiện [D1, tr. 1]."),
                   *[{"kind": "policy", "answer": "Kết luận [D1, tr. 42]."}] * 2)
    session = Session()
    with pytest.raises(ValueError, match="Chỉ dẫn"):
        agent(model, strict=True).ask(TEXT, session)
    assert len(model.logs) == 8 and not session.history


def test_rejected_answer_is_rewritten_once_from_the_same_evidence_with_the_reason():
    wrong = {"kind": "policy", "answer": "Kết luận [D1, tr. 42]."}
    model = Script(*prefix(1), choose("Điều kiện [D1, tr. 1]."), wrong,
                   {"kind": "policy", "answer": "Kết luận [D1, tr. 1]."})
    store, session = Store(), Session()
    result = agent(model, store, strict=True).ask(TEXT, session)
    assert result.text == "Kết luận [D1, tr. 1]." and len(store.batch) == 1
    first, second = model.logs[-2][1], model.logs[-1][1]
    rejected = second.pop("rejected")
    assert json.loads(rejected["answer"]) == wrong and "citation" in rejected["reason"]
    assert first == second
    assert len(session.history) == 1 and "42" not in session.history[0][1]


@pytest.mark.parametrize("answer", ["Cho mình biết loại pin nhé.", "Pin gì? Bao nhiêu Wh?"])
def test_clarification_with_the_wrong_number_of_questions_is_rewritten(answer):
    model = Script({"route": "clarify", "focus": "Thiếu loại pin"},
                   {"kind": "clarify", "answer": answer},
                   {"kind": "clarify", "answer": "Pin loại gì và bao nhiêu Wh?"})
    result = agent(model, strict=True).ask("Cục pin này mang được không?")
    assert result.kind == "clarify" and result.text == "Pin loại gì và bao nhiêu Wh?"
    assert "một dấu hỏi" in model.logs[1][0].instructions


def test_calculation_without_the_tool_runs_it_before_the_rewrite():
    answer = {"kind": "calculation", "answer": "Còn 0,8 kg."}
    model = Script(
        {"route": "direct", "focus": "7 kg trừ 6,2 kg"}, answer,
        [Call("calculate_baggage", {"baggage_type": "cabin", "total_kg": 7,
                                    "bags": [{"name": "Túi", "baggage_type": "cabin", "weight_kg": 6.2}]})],
        answer,
    )
    session = Session()
    result = agent(model, strict=True).ask("Vé 7 kg, túi 6,2 kg, còn bao nhiêu?", session)
    assert result.kind == "calculation" and result.actions == ["calculate_baggage"]
    assert model.logs[-1][1]["calculations"] and not session.pieces
    prompt = model.logs[-2][0].instructions
    assert all(name in prompt for name in ("bags", "weight_kg", "total_kg"))


def test_calculation_is_still_rejected_when_the_tool_gives_no_result():
    answer = {"kind": "calculation", "answer": "Còn 0,8 kg."}
    model = Script({"route": "direct", "focus": "Tính"}, answer, "Không tính.", answer)
    session = Session()
    with pytest.raises(ValueError, match="phép tính"):
        agent(model, strict=True).ask("Còn bao nhiêu?", session)
    assert not session.history


def test_rejected_answer_is_not_rewritten_past_the_request_limit():
    model = Script(*prefix(1), choose("Căn cứ [D1, tr. 1]."),
                   {"kind": "policy", "answer": "Kết luận [D1, tr. 42]."})
    with pytest.raises(ValueError, match="Chỉ dẫn"):
        agent(model, strict=True, max_requests=6).ask(TEXT)
    assert len(model.logs) == 6


@pytest.mark.parametrize("compact", [True, False])
def test_branch_tools_are_read_only_and_receive_only_fresh_passages(compact):
    class Near(Store):
        def neighbours(self, chunk_id):
            return {"next": sample("C")} if chunk_id == "A" else {}

    def read(data):
        if isinstance(data, dict):
            return [Call("read", {"refs": ["C1"]})]
        row, = data[0]["matches"]
        if row["ref"] == "C1":
            assert row["next"]["ref"] == "C3" and "text" not in row["next"]
            assert row["next"]["summary"] == "Tóm tắt C"
            return [Call("read", {"refs": ["C3"]}), Call("read", {"refs": ["C22"]}),
                    Call("update_baggage", {"name": "Túi", "baggage_type": "cabin"})]
        assert row["text"] == "Trích đoạn C"
        assert row["begin"] == r"<\beginchunk{C3}>"
        assert row["end"] == "</endchunk{C3}>"
        assert "error" in data[1] and "error" in data[2]
        return "Đọc thêm [D1, tr. 1]."

    model = Script(*prefix(1), read, "Kết luận [D1, tr. 1].")
    session = Session()
    events = []
    result = agent(model, Near(), compact_results=compact, trace=events.append).ask(TEXT, session)
    assert result.requests == 8 and result.citations["D1, tr. 1"].chunk_ids == ("A", "C")
    assert session.pieces == ()
    assert [p["ref"] for p in model.logs[-1][1]["passages"]] == ["C1", "C3"]
    steps = [e for e in events if e["stage"] == "evidence" and "request" in e]
    assert set(steps[0]["tools"]) == set(steps[1]["tools"]) == {"read"}
    assert set(steps[1]["readable"]["read"]) == {"C2", "C3", "D1"}
    assert "begin" not in steps[1]["input"][0]["matches"][0]
    assert steps[1]["model_input"][0]["matches"][0]["begin"] == r"<\beginchunk{C1}>"
    for row in model.logs[-1][1]["passages"]:
        assert row["begin"] == r"<\beginchunk{" + row["ref"] + "}>"
        assert row["end"] == "</endchunk{" + row["ref"] + "}>"


def test_shared_section_handles_resolve_to_summaries_then_only_unread_originals():
    events = []
    links = {}

    def reader(data):
        if isinstance(data, dict):
            row = data["issues"]["1"]["result"]["candidates"][0]
            assert (row["doc_ref"], row["section_ref"]) == ("D1", "H1")
            assert row["section_summary"] == "Mục một"
            return [Call("read", {"refs": [row["doc_ref"]]})]
        step = next(e for e in reversed(events) if e.get("stage") == "evidence" and "request" in e)
        if "documents" in data[0]:
            links.update({r["title"]: r["ref"] for r in data[0]["documents"][0]["outline"]})
            assert links == {"one": "H1", "two": "H2", "three": "H3"}
            assert "D1" not in step["readable"]["read"]
            assert "Trích đoạn" not in str(data)
            return [Call("read", {"refs": [links[k]]}) for k in links]
        if "sections" in data[0]:
            assert [[r["ref"] for r in x["sections"][0]["chunks"]] for x in data] == [
                ["C1", "C2"], ["C2", "C3"], ["C1", "C2"]
            ]
            assert "Trích đoạn" not in str(data)
            assert step["readable"] == {"read": ["C1", "C2", "C3"]}
            return [Call("read", {"refs": ["C1", "C2"]}),
                    Call("read", {"refs": ["C2", "C3"]})]
        assert [r["text"] for r in data[1]["matches"]] == ["Trích đoạn C"]
        assert not step["readable"]
        return "Đã xem [D1, tr. 1], [D1, tr. 1] và [D1, tr. 1]."

    model = Script(*prefix(1), reader, "Đã xem [D1, tr. 1].")
    result = agent(model, SharedSections(), trace=events.append).ask(TEXT)
    assert result.citations["D1, tr. 1"].chunk_ids == ("A", "B", "C")
    assert [r["ref"] for r in model.logs[-1][1]["passages"]] == ["C1", "C2", "C3"]


def test_long_section_lists_all_summaries_and_only_opens_selected_chunk():
    class LongSection(SharedSections):
        sections = {"one": "ABCDEFGHIJKLM", "two": "JKL"}

    def reader(data):
        if isinstance(data, dict):
            return [Call("read", {"refs": ["H1"]})]
        if "sections" in data[0]:
            rows = data[0]["sections"][0]["chunks"]
            assert len(rows) == 13 and "next_ref" not in data[0]
            assert "Trích đoạn" not in str(data)
            assert rows[-1]["summary"] == "Tóm tắt M"
            return [Call("read", {"refs": [rows[-1]["ref"]]})]
        assert [row["text"] for row in data[0]["matches"]] == ["Trích đoạn M"]
        return "Đã xem [D1, tr. 1]."

    model = Script(*prefix(1), reader, "Đã xem [D1, tr. 1].")
    answer = agent(model, LongSection()).ask(TEXT)
    assert answer.citations["D1, tr. 1"].chunk_id == "M"
    assert len(model.logs[-1][1]["passages"]) == 1


def test_two_reads_in_one_reply_do_not_repeat_or_leave_stale_links():
    def reader(data):
        if isinstance(data, dict):
            return [Call("read", {"refs": ["C1"]}),
                    Call("read", {"refs": ["C1", "C2"]})]
        assert data[1]["matches"][0]["ref"] == "C2"
        assert data[0]["matches"][0]["section_ref"] == "H1"
        assert len(data[1]["matches"]) == 1
        return "Đã xem [D1, tr. 1] và [D1, tr. 1]."

    model = Script(*prefix(1), reader, "Đã xem [D1, tr. 1].")
    assert agent(model, SharedSections()).ask(TEXT).citations["D1, tr. 1"].chunk_ids == ("A", "B")


@pytest.mark.parametrize("route", ["urgent", "clarify", "direct"])
def test_dialogue_can_finish_without_research(route):
    model = Script({"route": route, "focus": "Cần làm rõ"}, "Bạn mang gì?")
    store = Store()
    result = agent(model, store).ask("PNR ABC123, cái này được chứ?")
    assert result.requests == 2 and not store.batch
    assert model.logs[-1][2] == "none" and not model.logs[-1][0].functions
    assert all("ABC123" not in str(data) for _, data, _ in model.logs)


def test_minimum_budget_groups_both_issues_and_always_reserves_response():
    model = Script(*prefix(), choose("Cả hai [D1, tr. 1]."), "Chưa đủ.")
    result = agent(model, max_requests=6).ask(TEXT)
    assert result.requests == 6
    chat, data, _ = model.logs[4]
    assert list(data["issues"]) == ["1", "2"] and [fn["name"] for fn in chat.functions] == ["read"]
    assert str(data).count("Tóm tắt A") == 1
    last, payload, _ = model.logs[-1]
    assert payload["passages"][0]["ref"] == "C1"
    assert "đã chọn đoạn" in payload["issues"]["2"]["finding"]
    assert not last.functions and "revisit" not in last.instructions


def test_error_in_one_reader_does_not_discard_other_evidence():
    def unavailable(data):
        raise ModelError("sensitive response")

    model = Script(*prefix(), unavailable, choose("Ngoài phạm vi [D1, tr. 300]."),
                   "Đã xác minh một phần [D1, tr. 1].")
    result = agent(model).ask(TEXT)
    inputs = str(model.logs[-1][1])
    assert "sensitive response" not in inputs
    assert model.logs[-1][1]["issues"]["2"]["finding"] == "Ngoài phạm vi [D1, tr. 300]."
    assert "Trích đoạn A" in inputs and "D1, tr. 1" in result.citations


def test_failure_does_not_change_history_or_commit_partial_inventory():
    model = Script(
        {"route": "direct", "focus": "Túi", "inventory": "update_baggage"},
        [Call("update_baggage", {"name": "Túi", "baggage_type": "cabin"})],
        *[{"answer": "Sai [D1, tr. 42].", "kind": "policy"}] * 2,
    )
    session = Session()
    with pytest.raises(ValueError, match="Chỉ dẫn"):
        agent(model, strict=True).ask("Thêm túi xách tay giúp mình.", session)
    assert model.logs[-1][1]["bags"][0]["name"] == "Túi"
    assert not session.history and not session.pieces and not session.memory.turns


def test_one_turn_history_and_recalled_evidence_survive_new_forks():
    session = Session()
    model = Script(*prefix(1), choose("A [D1, tr. 1]."), "A [D1, tr. 1].",
                   {"route": "direct", "focus": "Đọc lại"}, "A [D1, tr. 1].")
    runner = agent(model)
    runner.ask(TEXT, session)
    second = runner.ask("Nói lại giúp mình.", session)
    assert second.citations["D1, tr. 1"].chunk_id == "A" and model.starts == 2
    assert model.logs[-1][0].history == ((TEXT, "A [D1, tr. 1]."),)
    assert len(model.logs[-1][1]["passages"]) == 1


@pytest.mark.parametrize("budget", [6, 7, 8, 9, 12])
def test_greedy_workers_cannot_spend_combined_answer_budget(budget):
    def worker(data):
        return [Call("read", {"refs": ["C1"]})]

    readers = [worker] * min(2, max(1, (budget - 5) // 2))
    model = Script(*prefix(), *readers, "Đã xem [D1, tr. 1].")
    answer = agent(model, max_requests=budget).ask(TEXT)
    assert len(model.logs) == answer.requests == budget
    assert not model.logs[-1][0].functions
    assert "issues" in model.logs[-1][1] and "D1, tr. 1" in answer.citations


def test_invalid_plan_cannot_be_applied_to_wrong_issue():
    model = Script(
        *prefix()[:2], {"searches": [{"questions": ["Câu nhóm?", "Câu khác?"], "carrier": "VN"}]},
        choose("A [D1, tr. 1]"), choose("B [D1, tr. 1]"), "Xong [D1, tr. 1].",
    )
    store = Store()
    agent(model, store).ask(TEXT)
    queries = [q for row in store.batch for q in row]
    assert all(q.carrier is None for q in queries)
    assert set(GENERAL) <= {q.query_text for q in queries}
    assert not {"Câu nhóm?", "Câu khác?"} & {q.query_text for q in queries}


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
    model = Script(*prefix(), choose("Một [D1, tr. 1]."), choose("Hai [D1, tr. 1]."), "Xong.")
    agent(model, trace=lambda event: report(clean_trace(event))).ask(TEXT)
    text = buffer.getvalue()
    assert "Đồ ăn › Bánh mì" in text and "Doc2Query · Câu gợi ý" in text
    assert text.count("chọn · C1 → [D1, tr. 1]") == 2
    assert text.count("Trích đoạn A") == 1 and "Đoạn gốc · [C1]" in text
    assert "Theo nhóm" in text and "Cụ thể" in text
    assert text.count("Tra cứu chung · 5 câu") == 1
    assert "Một [D1, tr. 1]." in text and "Hai [D1, tr. 1]." in text
    assert "flight_date" not in text and "carrier=VJ" in text
    assert "user · hybrid" in text and text.count("Đánh giá và trả lời") == 1


def test_evidence_text_reaches_diagnostic_and_review_verbatim_even_without_sources():
    from io import StringIO

    from flight_baggage_agent.interfaces.cli.agent import clean_trace
    from flight_baggage_agent.interfaces.cli.diagnostic import Diagnostic

    first = "  Nhánh một [D1, tr. 1]\n\n  Ngoại lệ [D1, tr. 300] và [C2].  \n"
    second = "Chưa mở đoạn nào.\n  Chưa đủ căn cứ."
    model = Script(*prefix(), choose(first), second, "Chưa đủ căn cứ.")
    events = []
    agent(model, trace=events.append).ask(TEXT)
    buf = StringIO()
    report = Diagnostic(buf)
    for event in events:
        report(clean_trace(event))
    findings = {event["issues"][0]: event["finding"] for event in events if "finding" in event}
    assert findings == {1: first, 2: second}
    assert [row["finding"] for row in model.logs[-1][1]["issues"].values()] == [first, second]
    for issue, original in findings.items():
        assert f"Nhánh [{issue}] · Căn cứ và điều kiện\n{original}\n" in buf.getvalue()


def test_diagnostic_explains_why_branch_has_no_finding():
    from io import StringIO

    from flight_baggage_agent.interfaces.cli.diagnostic import Diagnostic

    buffer = StringIO()
    model = Script(*prefix(1), [Call("read_document", {"ref": "C1"})],
                   "Cần làm rõ.")
    agent(model, max_requests=6, trace=Diagnostic(buffer)).ask(TEXT)
    text = buffer.getvalue()
    assert "Hết lượt dành cho nhánh" in text
    assert "Bỏ qua · read_document" in text and "Không còn vòng nghiên cứu thêm" in text


@pytest.mark.parametrize("bags,flight", [(False, False), (False, True), (True, False)])
def test_empty_session_never_advertises_calculator_in_any_parallel_stage(bags, flight):
    from flight_baggage_agent.domain.models.trip import Trip
    from flight_baggage_agent.domain.services.packing import Piece

    events = []
    session = Session(
        trip=Trip(mentioned_carrier="VJ") if flight else Trip(),
        pieces=(Piece(name="Túi", baggage_type="cabin"),) if bags else (),
    )
    model = Script(*prefix(1), choose("Kết quả [D1, tr. 1]."), "Xong.")
    agent(model, trace=events.append).ask(TEXT, session)
    for event in events:
        if event.get("stage") in {"conversation", "evidence"} and "functions" in event:
            names = {f["name"] for f in event["functions"]}
            assert ("calculate_baggage" in names) == (bags and event["stage"] == "evidence")
            assert "get_flight_context" not in names and "get_baggage" not in names
            assert "update_baggage" not in names


def test_all_eligible_candidates_shown_once_and_only_selected_originals_enter_merge():
    class Many(Store):
        def search_many(self, queries, options):
            assert options.thresholds and all(q.top_k == 1 for q in queries)
            hits = tuple(sample(f"item-{i:03d}").model_copy(update={
                "excerpt": f"section {i} " + "some words " * 80,
            }) for i in range(120))
            hidden = sample("foreign").model_copy(update={"carriers": ("VN",)})
            return ResearchBatch(results=tuple(
                (q, SearchResponse(hits=(*hits, hidden), retrieval_mode="hybrid")) for q in queries
            ))

    def worker(data):
        if isinstance(data, dict):
            r = data["issues"]["1"]["result"]
            assert len(r["candidates"]) == r["available"] == 120
            assert r["candidates"][-1]["ref"] == "C120"
            assert "next_ref" not in r and "foreign" not in str(r)
            assert "score" not in str(r) and "rank" not in str(r)
            return [Call("read", {"refs": ["C120", "C120"]})]
        assert data[0]["matches"][0]["ref"] == "C120"
        assert len(data[0]["matches"][0]["text"]) > 800
        return "Đoạn đã chọn [D1, tr. 1]."

    model = Script(*prefix(1), worker, "Đã xem [D1, tr. 1].")
    result = agent(model, Many()).ask(TEXT)
    assert model.logs[3][1]["selection_hint"] == selection_hint(120)
    assert result.citations["D1, tr. 1"].chunk_id == "item-119"
    input_data = model.logs[-1][1]
    assert len(input_data["passages"]) == 1 and "candidates" not in str(input_data)


def test_candidate_cannot_be_guessed_and_preview_never_becomes_an_original():
    def reader(data):
        if isinstance(data, dict):
            return [Call("read", {"refs": ["C999"]})]
        assert "error" in data[0]
        return "Không hợp lệ [C1]"

    model = Script(*prefix(1), reader, "Chưa xác minh.")
    result = agent(model).ask(TEXT)
    assert not result.citations
    assert "passages" not in model.logs[-1][1]
    assert model.logs[-1][1]["issues"]["1"]["finding"] == "Không hợp lệ [C1]"


def test_no_request_limit_can_exceed_standard_twelve_calls():
    class NineChunks(Store):
        def search_many(self, queries, options):
            hits = tuple(sample(str(i)) for i in range(9))
            return ResearchBatch(results=tuple(
                (q, SearchResponse(hits=hits, retrieval_mode="hybrid")) for q in queries
            ))

    calls = 0

    def reader(data):
        nonlocal calls
        calls += 1
        if calls < 10:
            return [Call("read", {"refs": [f"C{calls}"]})]
        return "Đã xem [D1, tr. 1]."

    model = Script(*prefix(1), reader, "Xong [D1, tr. 1].")
    result = agent(model, NineChunks(), no_request_limit=True).ask(TEXT)
    assert result.requests == 15 and calls == 10
    with pytest.raises(ValueError):
        agent(model, no_request_limit=True, max_requests=12)


def test_no_request_limit_reads_three_batches_of_ten_chunks():
    class ManyChunks(Store):
        def search_many(self, queries, options):
            hits = tuple(sample(str(i)) for i in range(30))
            return ResearchBatch(results=tuple(
                (q, SearchResponse(hits=hits, retrieval_mode="hybrid")) for q in queries
            ))

    read_refs = []

    def reader(data):
        if isinstance(data, list):
            assert len(data) == 10
            read_refs.extend(item["matches"][0]["ref"] for item in data)
        if len(read_refs) == 30:
            return "Đã đọc [D1, tr. 1]."
        start = len(read_refs) + 1
        return [Call("read", {"refs": [f"C{i}"]}) for i in range(start, start + 10)]

    model = Script(*prefix(1), reader, "Xong [D1, tr. 1].")
    result = agent(model, ManyChunks(), no_request_limit=True).ask(TEXT)
    assert read_refs == [f"C{i}" for i in range(1, 31)]
    assert "D1, tr. 1" in result.citations


def test_plan_keeps_both_questions_even_for_eight_issues():
    def read(data):
        assert len(data["issues"]) == 2
        return "Chưa chọn"

    model = Script(
        prefix()[0],
        {"issues": [{"question": f"Nhóm (vật {i})?", "quote": f"vật {i}", "nodes": [2]}
                    for i in range(8)]},
        {"searches": [{"questions": [f"Nhóm {i}?", f"Vật {i}?"]} for i in range(8)]},
        *([read] * 4), "Chưa rõ.",
    )
    store = Store()
    agent(model, store, no_request_limit=True).ask("Tôi mang " + ", ".join(f"vật {i}" for i in range(8)))
    assert [len(batch) for batch in store.batch] == [17]
    assert [q.query_text for q in store.batch[0][-2:]] == ["Nhóm 7?", "Vật 7?"]


def test_missing_pair_is_rebuilt_only_for_the_affected_branch():
    events = []
    model = Script(
        *prefix()[:2], {"searches": {
            "2": {"questions": [GENERAL[1], SPECIFIC[1]], "carrier": "VJ"},
            "1": {"questions": [SPECIFIC[0]]},
        }},
        choose("A [D1, tr. 1]"), choose("B [D1, tr. 1]", "C1"), "Xong [D1, tr. 1].",
    )
    agent(model, trace=events.append).ask(TEXT)
    first, second = [e["search"] for e in events if e["stage"] == "lookup"]
    assert len(first["questions"]) == 2 and first["questions"][1] == GENERAL[0]
    assert "carrier" not in first
    assert second["questions"] == [GENERAL[1], SPECIFIC[1]] and second["carrier"] == "VJ"
    assert len([e for e in events if "recovery" in e]) == 1


@pytest.mark.parametrize("handle", ["D1", "H1"])
def test_guide_only_match_can_open_originals_without_any_chunk_preview(handle):
    class Guides(SharedSections):
        def search_many(self, queries, options):
            assert options.expansions == 0
            guide = GuideMatch(
                anchor=sample("A"), title="Điều kiện mẫu", summary="Hướng dẫn mang thực phẩm",
                page_start=1, page_end=3,
            )
            result = SearchResponse(hits=(), retrieval_mode="hybrid", guides=(
                guide, guide.model_copy(update={"section_id": "two", "title": "Thực phẩm", "summary": ""}),
                guide.model_copy(update={"anchor": sample("X").model_copy(update={"carriers": ("VN",)})}),
            ))
            return ResearchBatch(results=tuple((q, result) for q in queries))

    def screen(data):
        assert [r["ref"] for r in data["candidates"]] == ["D1", "H1"]
        assert "Trích đoạn" not in str(data)
        assert all(r["navigation_only"] for r in data["candidates"])
        return {"keep": {"1": [handle]}}

    def open_guide(data):
        if isinstance(data, dict):
            row, = data["issues"]["1"]["result"]["candidates"]
            assert row["ref"] == handle
            return [Call("read", {"refs": [handle]})]
        if "documents" in data[0]:
            assert not data[0].get("passages")
            heading = next(row for row in data[0]["documents"][0]["outline"] if row["title"] == "two")
            assert heading["ref"] == "H1"
            return [Call("read", {"refs": [heading["ref"]]})]
        if "sections" in data[0]:
            assert "Trích đoạn" not in str(data)
            assert [r["summary"] for r in data[0]["sections"][0]["chunks"]] == ["Tóm tắt B", "Tóm tắt C"]
            return [Call("read", {"refs": [data[0]["sections"][0]["chunks"][0]["ref"]]})]
        assert [r["text"] for r in data[0]["matches"]] == ["Trích đoạn B"]
        return "Có căn cứ [D1, tr. 1]."

    model = Script(*prefix(1), open_guide, "Xem [D1, tr. 1].", filters=(screen,))
    result = agent(model, Guides()).ask(TEXT)
    assert result.citations["D1, tr. 1"].chunk_id == "B"
    assert "Hướng dẫn mang thực phẩm" not in str(model.logs[-1][1])
    assert not any("Trích đoạn A" in str(data) for _, data, _ in model.logs)


def test_shared_filter_deduplicates_questions_and_rejects_cross_issue_choices():
    class Split(Store):
        def search_many(self, queries, options):
            self.batch.append(queries)
            return ResearchBatch(results=tuple(
                (q, SearchResponse(hits=(() if q.query_id == "user" else (sample("B"),)),
                                   retrieval_mode="hybrid"))
                for q in queries
            ))

    def screen(data):
        assert len(data["candidates"]) == 1
        assert data["candidates"][0]["issues"] == [1, 2]
        return {"keep": {"1": ["C1"], "2": ["C2"]}}

    store = Split()
    model = Script(*prefix()[:2], {"searches": [
        {"questions": [GENERAL[0], TEXT]}, {"questions": [GENERAL[0].upper(), TEXT]},
    ]}, choose("Một [D1, tr. 1]."), "Xong [D1, tr. 1].", filters=(screen,))
    result = agent(model, store).ask(TEXT)
    assert [q.query_text for q in store.batch[0]] == [TEXT, GENERAL[0]]
    assert len(store.batch) == result.actions.count("research") == 1
    assert "Không có đoạn" in model.logs[-1][1]["issues"]["2"]["finding"]


def test_shared_original_keeps_each_readers_scope_when_opening_neighbours():
    class TwoCarriers(Store):
        def neighbours(self, chunk_id):
            return {side: sample(code).model_copy(update={"carriers": (code,)})
                    for side, code in (("previous", "VN"), ("next", "VJ"))}

    def reader(ref, carrier):
        def step(data):
            if isinstance(data, dict):
                return [Call("read", {"refs": [ref]})]
            row, = data[0]["matches"]
            assert row["ref"] == "C1"
            side = "previous" if carrier == "VN" else "next"
            assert row[side]["summary"] == "Tóm tắt " + carrier
            assert ("next" if side == "previous" else "previous") not in row
            return "Đã xem [D1, tr. 1]."
        return step

    plan = prefix()[2]
    plan["searches"][0]["carrier"] = "VN"
    model = Script(*prefix()[:2], plan, reader("C1", "VN"), reader("C1", "VJ"), "Xong [D1, tr. 1].")
    agent(model, TwoCarriers()).ask(TEXT)
    assert len(model.logs[3][1]["candidates"]) == 2


def test_filter_cannot_grant_an_out_of_scope_candidate_to_a_different_issue():
    class Split(Store):
        def search_many(self, queries, options):
            hits = (sample("A").model_copy(update={"carriers": ("VN",)}),
                    sample("B").model_copy(update={"carriers": ("VJ",)}))
            return ResearchBatch(results=tuple(
                (q, SearchResponse(hits=hits, retrieval_mode="hybrid")) for q in queries
            ))

    def screen(data):
        assert [r["issues"] for r in data["candidates"]] == [[1], [2]]
        return {"keep": {"1": ["C2"], "2": ["C2"]}}

    plan = prefix()[2]
    plan["searches"][0]["carrier"] = "VN"
    model = Script(*prefix()[:2], plan, choose("Hai [D1, tr. 1].", "C2"), "Xem [D1, tr. 1].", filters=(screen,))
    result = agent(model, Split()).ask(TEXT)
    assert result.citations["D1, tr. 1"].query.carrier == "VJ"
    assert "Không có đoạn" in model.logs[-1][1]["issues"]["1"]["finding"]


def test_reader_can_open_candidate_directly_without_a_separate_tool_call():
    def read(data):
        if isinstance(data, dict):
            return [Call("read", {"refs": ["C2"]})]
        assert data[0]["matches"][0]["ref"] == "C2"
        assert data[0]["matches"][0]["text"] == "Trích đoạn B"
        return "Đã xem [D1, tr. 1]."

    result = agent(Script(*prefix(1), read, "Kết quả [D1, tr. 1].")).ask(TEXT)
    assert result.citations["D1, tr. 1"].chunk_id == "B"


def test_one_filter_only_even_when_reader_mixes_research_and_valid_reads():
    def read(data):
        if isinstance(data, dict):
            assert [r["ref"] for r in data["issues"]["1"]["result"]["candidates"]] == ["C1"]
            return [Call("research", {"questions": ["Điều kiện nào?", "Ngoại lệ nào?"]}),
                    Call("read", {"refs": ["C2"]}), Call("read", {"refs": ["C1"]})]
        assert "error" in data[0] and "error" in data[1]
        assert data[2]["matches"][0]["ref"] == "C1"
        return "Đã xem [D1, tr. 1]."

    model = Script(*prefix(1), read, "Xong [D1, tr. 1].", filters=(
        {"keep": {"1": ["C1", "C999"]}},
    ))
    events = []
    store = Store()
    result = agent(model, store, trace=events.append, no_request_limit=True).ask(TEXT)
    assert len(store.batch) == 1 and result.actions.count("research") == 1
    assert [c.chunk_id for c in result.citations.values()] == ["A"]
    assert [e["kept"] for e in events if "kept" in e] == [["C1"]]
    assert [e["unresolved_ref"] for e in events if "unresolved_ref" in e] == ["C999"]
    assert all(fn["name"] != "research" for chat, _, _ in model.logs for fn in chat.functions)
    assert "preview" not in str(model.logs[-1][1])


def test_next_passenger_turn_can_trigger_one_new_lookup():
    session, store = Session(), Store()
    replies = (*prefix(1), choose("A [D1, tr. 1]."), "Đã xem [D1, tr. 1].")
    runner = agent(Script(*replies, *replies), store, no_request_limit=True)
    runner.ask(TEXT, session)
    runner.ask("Tôi mang bánh mì trên chuyến bay sau thì sao?", session)
    assert len(store.batch) == 2
    assert [batch[0].query_text for batch in store.batch] == [TEXT, session.history[1][0]]


@pytest.mark.parametrize("choices", [["C2", "C1"], {"C2": "abridged ...", "C1": ""}])
def test_model_choices_reach_reader_in_order_without_quoting_previews(choices):
    def read(data):
        if isinstance(data, dict):
            rows = data["issues"]["1"]["result"]["candidates"]
            assert [row["ref"] for row in rows] == ["C2", "C1"]
            return [Call("read", {"refs": ["C2"]})]
        return "Đã xem [D1, tr. 1]."

    model = Script(*prefix(1), read, "Xong [D1, tr. 1].", filters=({"keep": {"1": choices}},))
    result = agent(model).ask(TEXT)
    assert result.citations["D1, tr. 1"].chunk_id == "B"


@pytest.mark.parametrize("keep", [{}, {"1": []}, {"C1": "", "C2": None}, ["C1", "C2"]])
def test_empty_or_unattributed_selection_never_exposes_candidates_or_retries_search(keep):
    store = Store()
    events = []
    model = Script(*prefix(1), "Chưa xác minh được.", filters=({"keep": keep},))
    result = agent(model, store, no_request_limit=True, trace=events.append).ask(TEXT)
    assert not result.citations and len(store.batch) == 1
    assert result.requests == 5 and result.text == "Chưa xác minh được."
    assert all(not stage.functions for stage, _, _ in model.logs)
    assert not any("request" in e for e in events if e["stage"] == "evidence")
    assert "passages" not in model.logs[-1][1]


def test_filter_failure_keeps_recalled_passage_without_empty_reader_or_tool_calls():
    def unavailable(_):
        raise ModelError("private error")

    model = Script(*prefix(1), choose("A [D1, tr. 1]."), "Xem [D1, tr. 1].",
                   *prefix(1), "Vẫn là [D1, tr. 1].", filters=(keep_all, unavailable))
    runner = agent(model, no_request_limit=True)
    session = Session()
    runner.ask(TEXT, session)
    reply = runner.ask(TEXT, session)
    assert reply.requests == 5 and reply.actions == ["research"]
    assert reply.citations["D1, tr. 1"].chunk_id == "A"
    payload = model.logs[-1][1]
    assert "Lọc thất bại" in payload["issues"]["1"]["finding"]
    assert "private error" not in str(payload)
    assert [row["begin"] for row in payload["passages"]] == [r"<\beginchunk{C1}>"]


def test_empty_branch_cannot_use_siblings_handles():
    model = Script(*prefix(), choose("Một [D1, tr. 1]."), "Xem [D1, tr. 1].",
                   filters=({"keep": {"1": [], "2": ["C1"]}},))
    result = agent(model, no_request_limit=True).ask(TEXT)
    assert result.requests == 7
    issues = model.logs[-1][1]["issues"]
    assert "Không có đoạn" in issues["1"]["finding"]
    assert issues["2"]["finding"] == "Một [D1, tr. 1]."


def malformed_reply(_):
    raise InvalidExtraction("Tool markup instead of text")


@pytest.mark.parametrize("bad", [
    malformed_reply, "Trả lời sớm [D1, tr. 999].", "",
    [Call("update_baggage", {"name": "Túi", "baggage_type": "checked"})],
])
def test_clarification_then_broken_decision_preserves_history_and_checks_evidence(bad):
    events = []
    model = Script(
        {"route": "clarify", "focus": "Cần biết vật phẩm."},
        {"kind": "clarify", "answer": "Bạn mang gì?"},
        bad, *prefix(1)[1:], choose("Đã đọc [D1, tr. 1]."),
        {"kind": "policy", "answer": "Đã kiểm tra [D1, tr. 1]."},
    )
    session = Session()
    runner = agent(model, trace=events.append, strict=True, no_request_limit=True)
    runner.ask("Mang theo được không?", session)
    history = tuple(session.history)
    answer = runner.ask("Bánh mì, mình bay Vietjet. PNR ABC123", session)
    assert answer.kind == "policy" and list(answer.citations) == ["D1, tr. 1"]
    assert len(session.history) == 2 and not session.pieces
    assert all(stage.history == history for stage, _, _ in model.logs[2:])
    assert not model.logs[2][0].functions
    for _, data, _ in model.logs[3:]:
        assert "ABC123" not in str(data) and "C999" not in str(data)
    assert any(e["stage"] == "conversation" and e.get("recovery") for e in events)


def test_combined_inventory_and_policy_reserve_last_request():
    model = Script(
        {**prefix()[0], "inventory": "update_baggage"},
        [Call("update_baggage", {"name": "Ba lô", "baggage_type": "cabin"})],
        prefix(1)[1], choose("Chọn đoạn"), "Đã xem [D1, tr. 1].",
    )
    session = Session()
    answer = agent(model, max_requests=6).ask("Thêm ba lô xách tay và kiểm tra đồ ăn.", session)
    assert session.pieces[0].name == "Ba lô"
    assert [d["name"] for d in model.logs[1][0].functions] == ["update_baggage"]
    assert answer.requests == 6 and "D1, tr. 1" in answer.citations


def test_optional_issue_group_and_empty_filters_do_not_drop_valid_scopes():
    model = Script(
        prefix()[0], {"issues": [{"question": GENERAL[0], "quote": "mang bánh mì",
                                 "group": "Đồ ăn", "nodes": [2]}]},
        {"searches": [{"questions": [GENERAL[0], SPECIFIC[0]], "carrier": "  ",
                       "country": "VN", "flight_date": "", "baggage_type": "cabin"}]},
        choose("Đã xem [D1, tr. 1]."), "Đã xem [D1, tr. 1].",
    )
    store = Store()
    agent(model, store).ask(TEXT)
    assert model.logs[2][1]["issues"]["1"]["paths"] == [["Đồ ăn", "Bánh mì"]]
    assert [q.query_text for q in store.batch[0]] == [TEXT, GENERAL[0], SPECIFIC[0]]
    assert all(q.country == "VN" and q.baggage_type == "cabin" and q.carrier is None
               and q.flight_date is None for q in store.batch[0])


def test_ontology_uses_passenger_quotes_only_including_followups():
    session = Session(history=[(TEXT, "Có cần kiểm dịch thực vật không?")])
    model = Script(
        {"route": "research", "focus": "Mua thêm hành lý"},
        {"issues": [
            {"quote": "kiểm dịch thực vật", "question": "Kiểm dịch thế nào?", "nodes": [1]},
            {"quote": "mang bánh mì", "question": GENERAL[0], "nodes": [2]},
            {"quote": "Mua thêm hành lý", "question": "Phí bao nhiêu?"},
            {"quote": "ang", "question": "Có cần mua thức ăn?", "nodes": [1]},
            {"quote": "để ăn", "question": GENERAL[1], "nodes": [3]},
            {"question": "Chính sách nhập cảnh?"},
        ]},
        prefix()[2], choose("A [D1, tr. 1]."), choose("B [D1, tr. 1]."), "Xong [D1, tr. 1].",
    )
    store = Store()
    agent(model, store).ask("Vietjet, Hà Nội đi Đà Nẵng.", session)
    issues = model.logs[2][1]["issues"]
    assert [issue["quote"] for issue in issues.values()] == ["mang bánh mì", "để ăn"]
    assert [issue["question"] for issue in issues.values()] == GENERAL
    assert len(store.batch) == 1


def test_no_matching_ontology_quote_falls_back_to_passenger_without_invented_nodes():
    model = Script(
        prefix()[0], {"issues": [{"quote": "thủ tục nhập cảnh", "question": "Khai gì?", "nodes": [2]}]},
        prefix(1)[2], choose("A [D1, tr. 1]."), "Xong [D1, tr. 1].",
    )
    agent(model).ask(TEXT)
    assert model.logs[2][1]["issues"] == {
        "1": {"question": TEXT, "quote": TEXT, "paths": [], "suggestions": []},
    }


def test_malformed_intermediate_outputs_keep_findings_and_originals_with_one_retry():
    from io import StringIO
    from flight_baggage_agent.interfaces.cli.diagnostic import Diagnostic

    stream = StringIO()
    model = Script(
        prefix()[0], "broken-issues", malformed_reply, choose("A [D1, tr. 1]."),
        '{"synthesis":"đọc "finding" sai"}', {"kind": "policy", "answer": "Kết quả [D1, tr. 1]."},
    )
    answer = agent(model, strict=True, trace=Diagnostic(stream), max_requests=8).ask(TEXT)
    assert answer.requests == 8 and stream.getvalue().count("Khôi phục") == 3
    last = model.logs[-1][1]
    assert last["issues"]["1"]["question"] == TEXT
    assert "đọc" not in str(last["issues"]) and "broken-issues" not in str(last)
    assert last["passages"][0]["text"] == "Trích đoạn A"


def test_broken_review_keeps_accepted_findings_without_copying_broken_json():
    model = Script(
        *prefix(), choose("A [D1, tr. 1]."), choose("B [D1, tr. 1]."), malformed_reply, "Đã xem [D1, tr. 1].",
    )
    agent(model).ask(TEXT)
    last = model.logs[-1][1]
    assert [row["finding"] for row in last["issues"].values()] == ["A [D1, tr. 1].", "B [D1, tr. 1]."]
    assert len(last["passages"]) == 1 and "assessment" not in last


def test_response_retry_once_only_for_format_failure_and_no_commit_if_still_invalid():
    model = Script({"route": "clarify", "focus": "Thiếu vật phẩm"}, malformed_reply, "Món nào?")
    result = agent(model).ask("Mang cái này lên được không?")
    assert result.requests == 3 and result.text == "Món nào?"
    assert all(not chat.functions and mode == "none" for chat, _, mode in model.logs[1:])
    session = Session()
    model = Script({"route": "direct", "focus": "Chào hỏi"}, "", malformed_reply)
    with pytest.raises(InvalidExtraction):
        agent(model, no_request_limit=True).ask("Chào", session)
    assert len(model.logs) == 3 and not session.history


def test_transport_failures_do_not_become_normal_conversation_turns():
    def unavailable(_):
        raise ModelError("HTTP 503")

    session = Session()
    for replies in [(unavailable,), (*prefix()[:2], unavailable),
                    (*prefix(1), choose("A"), unavailable)]:
        with pytest.raises(ModelError, match="503"):
            agent(Script(*replies)).ask(TEXT, session)
        assert not session.history and not session.pieces


def test_undeclared_call_cannot_loop_forever_in_unlimited_mode():
    def invalid_call(_):
        assert len(model.logs) == 5
        return [Call("update_baggage", {"name": "Túi", "baggage_type": "cabin"})]

    model = Script(
        *prefix(1), invalid_call, "Chưa đủ thông tin.",
    )
    session = Session()
    answer = agent(model, no_request_limit=True).ask(TEXT, session)
    assert not session.pieces and answer.requests == 6 and not answer.citations
    assert "không khả dụng" in model.logs[-1][1]["issues"]["1"]["finding"]
