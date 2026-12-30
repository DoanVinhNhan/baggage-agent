"""Deterministic tests for the real decision boundaries. No provider required."""

import json
from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest

from flight_baggage_agent.application.orchestrators.baggage_agent import (
    BaggageAgent,
    Session,
)
from flight_baggage_agent.application.ports.agent import Call, WebHit
from flight_baggage_agent.application.ports.baggage import Capability
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.application.ports.retriever import SearchResponse
from flight_baggage_agent.application.queries.agent_sources import Sources, redact
from flight_baggage_agent.application.queries.agent_tools import TOOLS, Query, declaration
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.trip import Trip
from flight_baggage_agent.domain.services.packing import Limits, Piece, assess


class Fake:
    def __init__(self, *steps):
        self.steps = iter(steps)
        self.turns = []
        self.choices = []

    def start(self, prompt, functions, *, history):
        self.history = history
        self.prompt = prompt
        self.set_functions(functions)
        return self

    def reset_context(self, instructions, history):
        self.prompt = instructions
        self.history = history

    def replace_question(self, question):
        self.refreshed = question

    def set_functions(self, functions):
        self.functions = functions

    def step(self, question, results, *, tool_choice):
        self.choices.append(tool_choice)
        self.turns.append((question, results))
        return next(self.steps)


def finish(answer="Xem điều kiện [D1, tr. 12].", kind="policy", **args):
    return [Call("finish", {"kind": kind, "answer": answer, **args})]


def search(query="power bank", **args):
    return Call("research", {"questions": [query], "baggage_type": "cabin", **args})


def hit(**changes):
    fields = {
        "evidence_id": "a",
        "source_id": "test",
        "chunk_id": "a",
        "title": "Tài liệu mẫu",
        "publisher": "Test",
        "version": "2",
        "locator": "Trang 12",
        "effective_status": "active",
        "verification_status": "verified",
        "authority_tier": 2,
        "excerpt": "Chỉ để kiểm thử.",
        "baggage_scope": "both",
        "public_for_llm": True,
        "url": "https://example.org/terms",
    }
    key = changes.get("chunk_id", "a")
    if key.isdigit() or key in {"b", "c", "new"}:
        fields["locator"] = "Trang " + {"b": "13", "c": "13", "new": "41"}.get(key, key)
    return Evidence(**{**fields, **changes})


def library(*entries):
    lib = Mock()
    codes = {"D": {}, "H": {}, "C": {e.chunk_id: f"C{i}" for i, e in enumerate(entries, 1)}}

    def reference(kind, key):
        ids = codes[kind]
        return ids.setdefault(key, f"{kind}{len(ids)+1}")

    lib.reference.side_effect = reference
    lib.neighbours.return_value = {}
    lib.read_summary.return_value = {"summary": ""}
    lib.read_document.side_effect = lambda cid, **kw: tuple(
        e for e in entries if e.chunk_id == cid
    )
    lib.search.return_value = SearchResponse(hits=entries, retrieval_mode="bm25_only")
    return lib


def test_parallel_search_original_question_and_complete_prose():
    text = "Tôi muốn mang theo và sử dụng, có được không?"
    reply = "Trả lời trực tiếp [D1, tr. 12].\n\nMột chi tiết cần chú ý."
    model = Fake([search(), search(query="pin"), search()], finish(reply))
    lib = library(hit(verification_status="preliminary"))
    result = BaggageAgent(model, lib).ask(text)
    assert model.turns[0][0] == text
    assert "classify-baggage" not in model.prompt
    assert lib.search.call_count == 2
    assert model.turns[1][1][2]["repeated"]
    assert model.turns[1][1][1]["matches"][0] == {"ref": "C1", "already_shown": True}
    assert result.requests == 2 and result.text == reply
    assert "Thông tin tham khảo" in result.render()
    assert "https://example.org/terms" in result.render() and "Trang 12" in result.render()
    assert "search_web" not in [f["name"] for f in model.functions]


def test_privacy_and_clarification():
    m = Fake(finish("Bạn bay hãng nào?", "clarify"))
    a = BaggageAgent(m, library()).ask("PNR ABC123, tôi muốn mang pin. me@example.org")
    assert a.requests == 1 and "ABC123" not in m.turns[0][0] and "me@" not in m.turns[0][0]


@pytest.mark.parametrize(
    "bad",
    [
        {"public_for_llm": False},
        {"authority_tier": 5},
        {"verification_status": "synthetic_test_fixture"},
        {"carriers": ["VN"]},
        {"countries": ["US"]},
        {"airports": ["SGN"]},
        {"route_types": ["international"]},
        {"effective_status": "superseded"},
        {"effective_from": "2027-01-01"},
        {"effective_to": "2025-12-01"},
        {"baggage_scope": "checked"},
    ],
)
def test_filters_apply_to_neighbours_as_well_as_hits(bad):
    trip = Trip.model_validate(
        {
            "segments": [
                {
                    "segment_id": "one",
                    "departure_date": "2026-12-21",
                    "operating_carrier": "VJ",
                    "marketing_carrier": "VN",
                    "origin": {"country": "VN", "airport": "HAN"},
                    "destination": {"country": "VN", "airport": "SGN"},
                }
            ]
        }
    )
    denied = hit(**bad, excerpt="NEVER SEND", chunk_id="b")
    lib = library(denied, hit())
    lib.neighbours.return_value = {"previous": denied, "next": hit(chunk_id="c")}
    m = Fake([search()], [Call("read", {"refs": ["C3"]})], finish("Nguồn [D1, tr. 13]."))
    a = BaggageAgent(m, lib).ask("Kiểm tra", Session(trip))
    q = lib.search.call_args.args[0]
    assert q.carrier == "VJ" and q.country == "VN" and q.flight_date == date(2026, 12, 21)
    assert "NEVER SEND" not in str(m.turns) and a.citations["D1, tr. 13"].chunk_id == "c"


@pytest.mark.parametrize(
    "text", ["Không có dẫn chứng", "[D1, tr. 13]", "[D1, tr. 12] https://other.example", "[0]", "[D1, tr. 12] [D1, tr. 9]"]
)
def test_citation_validation_never_displays_bad_draft(text):
    model = Fake([search()], finish(text), finish())
    result = BaggageAgent(model, library(hit())).ask("Kiểm tra")
    assert "error" in model.turns[2][1][0]
    assert result.text == "Xem điều kiện [D1, tr. 12]." and result.requests == 3


@pytest.mark.parametrize("query", ["a@foo.com", "PNR ABC123", "0123456789", "https://bad.example"])
def test_no_identifier_search(query):
    lib = library()
    model = Fake([search(query=query)], finish("Chưa có dữ liệu.", "insufficient"))
    BaggageAgent(model, lib).ask("Kiểm tra")
    lib.search.assert_not_called()


def test_multi_leg_filters_and_conflicting_arguments():
    trip = Trip.model_validate(
        {
            "segments": [
                {"segment_id": "a", "operating_carrier": "VN"},
                {"segment_id": "b", "operating_carrier": "VJ"},
            ]
        }
    )
    m = Fake([search(), search(carrier="VN", segment_id="b"), search(segment_id="b")], finish())
    lib = library(hit())
    BaggageAgent(m, lib).ask("Kiểm tra", Session(trip))
    spec = next(f for f in m.functions if f["name"] == "research")
    schema = spec["parametersJsonSchema"]
    assert schema["properties"]["segment_id"]["enum"] == ["a", "b"]
    assert "segment_id" in schema["required"]
    lib.search.assert_called_once()
    assert lib.search.call_args.args[0].carrier == "VJ"
    assert all("error" in r for r in m.turns[1][1][:2])


def bag(name, weight, kind="checked", **info):
    return Piece(name=name, weight_kg=weight, baggage_type=kind, **info)


def test_total_per_bag_and_axes_are_independent():
    pieces = (bag("A", 25, dimensions_cm=(55, 25, 40)), bag("B", 15), bag("C", 4, "cabin"))
    result = assess(
        pieces,
        "checked",
        Limits(
            pieces=2,
            per_piece_kg=23,
            total_kg=46,
            max_dimensions_cm=(40, 55, 20),
            max_linear_cm=115,
        ),
    )
    assert result["count"] == 2 and result["total_kg"] == 40
    assert result["total_excess_kg"] == 0 and result["extra_pieces"] == 0
    assert result["pieces"][0]["excess_kg"] == 2 and result["pieces"][1]["spare_kg"] == 8
    assert result["pieces"][0]["axis_excess_cm"] == [0, 0, 5]
    assert result["pieces"][0]["excess_cm"] == 5
    assert assess((bag("A", 0.1), bag("B", 0.2)), "checked", Limits())["total_kg"] == Decimal("0.3")
    unknown = assess((bag("A", None),), "checked", Limits(total_kg=10, pieces=0))
    assert unknown["total_kg"] is None and "total_excess_kg" not in unknown
    assert unknown["extra_pieces"] == 1


@pytest.mark.parametrize(
    "trip",
    [
        Trip(),
        Trip(mentioned_carrier="Vietjet"),
        Trip(route_type="domestic"),
        Trip.model_validate({"segments": [{"segment_id": "A"}]}),
    ],
)
@pytest.mark.parametrize("has_bags", [False, True])
def test_session_readers_only_exposed_with_data(trip, has_bags):
    session = Session(trip=trip, pieces=(bag("A", 5),) if has_bags else ())
    model = Fake("Đã xem.")
    BaggageAgent(model, library(), strict=False).ask("Tôi bay Vietjet, có một vali.", session)
    names = {f["name"] for f in model.functions}
    has_trip = bool(trip.mentioned_carrier or trip.route_type or trip.segments)
    assert ("get_flight_context" in names) == has_trip
    assert ("get_baggage" in names) == has_bags
    assert {"update_baggage", "calculate_baggage"} <= names


@pytest.mark.parametrize("name", ["get_flight_context", "get_baggage"])
def test_hidden_session_readers_are_unavailable(name):
    model = Fake([Call(name, {})], "Chưa có dữ liệu.")
    BaggageAgent(model, library(), strict=False).ask("Xem giúp tôi.")
    assert model.turns[1][1] == [{"error": "Công cụ không khả dụng."}]
    with pytest.raises(ModelError, match="không khả dụng"):
        BaggageAgent(Fake([Call(name, {})]), library()).ask("Xem giúp tôi.")


def test_state_across_questions_and_ticket():
    session = Session(
        Trip.model_validate(
            {
                "segments": [
                    {
                        "segment_id": "a",
                        "purchased_allowance": {"per_piece_kg": {"value": 23, "state": "provided"}},
                    }
                ]
            }
        )
    )
    update = Call(
        "update_baggage", {"name": "A", "weight_kg": 25, "baggage_type": "checked", "items": ["áo"]}
    )
    calc = Call("calculate_baggage", {"baggage_type": "checked"})
    model = Fake(
        [update, calc],
        finish("Vượt 2 kg.", "calculation"),
        [
            Call("get_baggage", {}),
            Call("get_flight_context", {}),
            Call("update_baggage", {"name": "A", "weight_kg": 21, "baggage_type": "checked"}),
            calc,
        ],
        finish("Đã cập nhật.", "inventory"),
    )
    agent = BaggageAgent(model, library())
    agent.ask("Thêm kiện A 25 kg.", session)
    agent.ask("Giảm còn 21 kg.", session)
    assert model.turns[1][1][1]["pieces"][0]["excess_kg"] == "2"
    assert model.history == (("Thêm kiện A 25 kg.", "Vượt 2 kg."),)
    assert "Thêm kiện A" not in model.turns[2][0]
    assert model.turns[3][1][0]["pieces"][0]["weight_kg"] == "25"
    assert model.turns[3][1][1]["segments"][0]["segment_id"] == "a"
    assert model.turns[3][1][3]["pieces"][0]["spare_kg"] == "2"
    assert session.pieces == (bag("A", 21, items=["áo"]),)


def test_missing_items_and_no_commit_on_error():
    session = Session()
    call = Call("update_baggage", {"name": "A", "baggage_type": "checked", "items": ["pin", "kéo"]})
    model = Fake(
        [
            call,
            Call("calculate_baggage", {"baggage_type": "checked"}),
            search(baggage_type="checked"),
        ],
        finish(checked_items=["pin"]),
        finish(checked_items=["pin"]),
    )
    with pytest.raises(ModelError):
        BaggageAgent(model, library(hit()), max_requests=3).ask("Kiểm tra cả vali", session)
    assert not session.pieces and not session.history
    assert "error" in model.turns[2][1][0]


def test_web_is_advisory_and_opt_in():
    web = Mock()
    web.search.return_value = [WebHit("Tài liệu", "https://vietjetair.com/", "Đoạn mẫu")]
    model = Fake([Call("search_web", {"query": "terms of carriage"})], finish("Xem [W1]."))
    result = BaggageAgent(model, library(), web=web).ask("Kiểm tra")
    assert result.citations["W1"].advisory and result.searches[0]["mode"] == "web"


def test_budget_and_unsupported_calls():
    lib = library()
    model = Fake([search()], [search()])
    with pytest.raises(ModelError):
        BaggageAgent(model, lib, max_requests=2).ask("Kiểm tra")
    lib.search.assert_called_once()
    for calls in ([Call("exec", {})], [search()] * 9, []):
        with pytest.raises(ModelError):
            BaggageAgent(Fake(calls), lib).ask("Kiểm tra")
    lib.search.assert_called_once()


def test_declarations():
    for name in TOOLS:
        spec = declaration(name)
        assert "$ref" not in str(spec)
        assert spec["name"] == name
        assert spec["description"]
        assert spec["parametersJsonSchema"]["type"] == "object"
    assert declaration("calculate_baggage")["parametersJsonSchema"]["properties"]["total_kg"] == {
        "type": "number"
    }


def test_repacking_updates_and_invalidates_old_weight():
    session = Session(pieces=(bag("A", 25, items=["áo"]), bag("B", 15)))
    calc = Call("calculate_baggage", {"baggage_type": "checked", "per_piece_kg": 23})
    update = Call(
        "update_baggage", {"baggage_type": "checked", "name": "A", "items": ["áo", "giày"]}
    )
    model = Fake([calc, update, calc], finish("Cần cân lại kiện A.", "calculation"))
    BaggageAgent(model, library()).ask("Thêm giày vào A và tính lại", session)
    first, _, last = model.turns[1][1]
    assert first["minimum_transfer_kg"] == "2"
    assert last["total_kg"] is None and "minimum_transfer_kg" not in last
    assert session.pieces[0].weight_kg is None


def test_failed_web_does_not_retry():
    web = Mock()
    web.search.side_effect = ValueError("Lỗi web")
    query = Call("search_web", {"query": "terms"})
    model = Fake([query, query], finish("Cần đối chiếu thêm.", "insufficient"))
    BaggageAgent(model, library(), web=web).ask("Kiểm tra")
    web.search.assert_called_once()


def test_non_redistributable_weight():
    result = assess((bag("A", 25), bag("B", 22)), "checked", Limits(per_piece_kg=23))
    assert not result["can_redistribute_weight"] and "minimum_transfer_kg" not in result


def test_update_delete_and_separate_sessions():
    session = Session(pieces=(bag("C", 7, "cabin"),))
    model = Fake(
        [Call("update_baggage", {"baggage_type": "cabin", "name": "C", "remove": True})],
        finish("Đã bỏ C.", "inventory"),
        finish("Bạn mang vật gì?", "clarify"),
    )
    agent = BaggageAgent(model, library())
    agent.ask("Xóa C", session)
    assert not session.pieces
    agent.ask("Có được không?")
    assert not model.history


@pytest.mark.parametrize(
    "guide",
    [
        "item-safety",
        "international-travel",
        "dangerous-goods",
        "baggage-assessment",
        "baggage-repacking",
    ],
)
def test_only_requested_guidance_loaded_once(guide):
    if guide.startswith("baggage-"):
        call = Call(
            "calculate_baggage",
            {
                "guidance": guide,
                "baggage_type": "checked",
                "bags": [{"name": "A", "weight_kg": 25, "baggage_type": "checked"}],
            },
        )
        end = finish("Đã tính.", "calculation")
    else:
        call = search(guidance=guide)
        end = finish()
    model = Fake([call, call], end)
    BaggageAgent(model, library(hit())).ask("Kiểm tra.")
    first, second = model.turns[1][1]
    assert first["guidance"] and first["guidance"] not in model.prompt
    assert "guidance" not in second


@pytest.mark.parametrize(
    "draft",
    [
        "Bản nháp thiếu nguồn.",
        "Xem [D1, tr. 12] và [D1, tr. 99]. Xem https://example.org/other.",
        "Bạn bay hãng nào? Chặng nào?",
        "X" * 6600,
    ],
)
def test_preview_preserves_prose_without_attaching_fake_sources(draft):
    model = Fake([search()], draft)
    answer = BaggageAgent(model, library(hit()), strict=False).ask("Thử")
    assert model.choices == ["auto", "auto"]
    assert "finish" not in model.prompt
    assert "finish" not in [f["name"] for f in model.functions]
    assert answer.text == draft and answer.kind == "draft"
    assert set(answer.citations) == ({"D1, tr. 12"} if "[D1, tr. 12]" in draft else set())
    assert "Bản thử nghiệm" in answer.render()


def test_preview_allows_explicit_longer_budget_and_preserves_chat():
    session = Session()
    update = Call("update_baggage", {"baggage_type": "cabin", "name": "A", "weight_kg": 5})
    model = Fake([update], *[[Call("get_baggage", {})] for _ in range(7)], "Xong.", "Vẫn còn A.")
    agent = BaggageAgent(model, library(), strict=False, max_requests=9)
    assert agent.ask("Thêm kiện", session).requests == 9
    assert model.choices == ["auto"] * 8 + ["none"]
    assert session.pieces[0].name == "A"
    agent.ask("Kiện nào?", session)
    assert model.history == (("Thêm kiện", "Xong."),)


@pytest.mark.parametrize("compact", [False, True])
def test_final_context_reuses_restored_and_last_passages_once(compact):
    first = hit(excerpt="Đoạn gốc.", verification_status="preliminary")
    adjacent = hit(chunk_id="b", excerpt="Đoạn lân cận.")
    lib = library(first)
    lib.neighbours.return_value = {"next": adjacent}
    lib.read_summary.return_value = {"summary": "Tóm tắt tài liệu."}
    lib.read_outline.return_value = [
        {"section_id": "m1", "title": "Mục 1", "page_start": 1, "page_end": 2, "current": True}
    ]
    model = Fake(
        [search()],
        "Xem [D1, tr. 12].",
        [
            search(guidance="item-safety"),
            Call("read", {"refs": ["D1"]}),
            Call("read", {"refs": ["C2"]}),
        ],
        "Xem [D1, tr. 12] và [D1, tr. 13].",
    )
    agent = BaggageAgent(model, lib, strict=False, compact_results=compact, max_requests=2)
    session = Session()
    agent.ask("Thử PNR ABC123", session)
    answer = agent.ask("Còn điều kiện nào?", session)
    assert model.history == (("Thử PNR …", "Xem [D1, tr. 12]."),)
    question, results = model.turns[-1]
    assert not results and set(answer.citations) == {"D1, tr. 12", "D1, tr. 13"}
    assert not any(k in question for k in ("guidance", "section_ref", "power bank", "ABC123"))
    data = json.loads(question.split("\n\nDữ liệu phiên: ")[1])
    assert [(r["ref"], r["text"]) for r in data["passages"]] == [
        ("C1", first.excerpt), ("C2", adjacent.excerpt)
    ]
    assert data["passages"][0]["advisory"]
    assert "documents" not in data and "Tóm tắt tài liệu." not in question
    assert data["passages"][0]["pages_ref"] == {"page_start": 12, "page_end": 12}
    assert answer.citations["D1, tr. 12"].pages_ref == data["passages"][0]["pages_ref"]


def test_final_context_keeps_only_current_bags_and_calculations_without_guidance():
    calc = Call("calculate_baggage", {"baggage_type": "checked", "per_piece_kg": 23})
    update = Call("update_baggage", {"name": "A", "baggage_type": "checked", "weight_kg": 21})
    guided = Call("calculate_baggage", {**calc.args, "guidance": "baggage-assessment"})
    model = Fake([calc, update, guided], "Đã kiểm tra.")
    agent = BaggageAgent(model, library(), strict=False, max_requests=2)
    agent.ask("Kiểm tra.", Session(pieces=(bag("A", 25),)))
    question, results = model.turns[-1]
    assert not results and "guidance" not in question
    data = json.loads(question.split("\n\nDữ liệu phiên: ")[1])
    assert data["bags"][0]["weight_kg"] == "21"
    assert len(data["calculations"]) == 1
    assert data["calculations"][0]["pieces"][0]["spare_kg"] == "2"


def test_single_request_starts_with_synthesis_context_and_known_data():
    model = Fake("Đã kiểm tra.")
    agent = BaggageAgent(model, library(), strict=False, max_requests=1)
    agent.ask("Kiểm tra PNR ABC123", Session(pieces=(bag("A", 21),)))
    question, results = model.turns[0]
    assert not results and not model.functions and model.choices == ["none"]
    assert "ABC123" not in question and "công cụ" not in model.prompt
    assert "Chỉ trích dẫn đoạn gốc" in model.prompt
    assert json.loads(question.split("\n\nDữ liệu phiên: ")[1])["bags"][0]["weight_kg"] == "21"


def test_preview_does_not_discard_legacy_finish_when_metadata_invalid():
    model = Fake([Call("finish", {"answer": "Dữ liệu thử [D1, tr. 9].", "unexpected": 1}), search()])
    lib = library()
    answer = BaggageAgent(model, lib, strict=False, max_requests=1).ask("Thử")
    assert answer.text == "Dữ liệu thử [D1, tr. 9]." and not answer.citations
    assert model.choices == ["none"]
    assert model.functions == []
    lib.search.assert_not_called()


def test_preview_action_limit_forces_text_before_eighth_request():
    model = Fake([search()] * 8, [search()] * 8, "Đã kiểm tra.")
    events = []
    agent = BaggageAgent(model, library(hit()), strict=False, trace=events.append)
    assert agent.ask("Thử").requests == 3
    assert model.choices == ["auto", "auto", "none"]
    assert [e["functions"] for e in events if "functions" in e][-1] == []
    assert model.functions == []
    question, results = model.turns[-1]
    assert results == [] and question.count(hit().excerpt) == 1
    assert "already_shown" not in question and "công cụ" not in model.prompt
    final = next(e for e in events if e.get("request") == 3)
    assert len(final["input"]) == 8 and final["model_input"]["question"] == question


def test_preview_unexpected_last_tool_reports_name_without_side_effects():
    session = Session()
    first = Call("update_baggage", {"name": "A", "baggage_type": "checked"})
    lib = library()
    model = Fake([first], [search()])
    with pytest.raises(ModelError, match="Lượt 2.*research"):
        BaggageAgent(model, lib, strict=False, max_requests=2).ask("Thử", session)
    assert model.choices == ["auto", "none"]
    assert not session.pieces and not session.history
    lib.search.assert_not_called()


def test_preview_keeps_diagnostics_out_of_final_evidence():
    lib = library()
    model = Fake(
        [Call("search_web", {"query": "terms"}), Call("unknown", {})] + [search()] * 8,
        "Chưa đủ dữ kiện.",
    )
    trace = []
    agent = BaggageAgent(model, lib, strict=False, max_requests=2, trace=trace.append)
    assert agent.ask("Thử").text == "Chưa đủ dữ kiện."
    assert model.turns[1] == ("Thử", [])
    results = next(e["input"] for e in trace if e.get("request") == 2)
    assert len(results) == 10 and all("error" in results[i] for i in (0, 1, 8, 9))
    lib.search.assert_called_once()


def test_agent_exposes_one_read_argument_and_no_manual_navigation_in_prompt():
    events = []
    model = Fake([Call("search_knowledge", {"queries": ["quy định"]})], "Đã xem.")
    lib = library(hit())
    lib.chunk_info.return_value = {"section_id": "part", "section_title": "Một mục"}
    BaggageAgent(model, lib, strict=False, trace=events.append,
                 search_tool="search_knowledge").ask("Tra quy định")
    initial = {f["name"] for f in events[0]["functions"]}
    assert initial.isdisjoint({"read", "read_section", "read_neighbours", "read_document", "select_chunks"})
    schemas = {f["name"]: f["parametersJsonSchema"] for f in model.functions}
    assert "search_web" not in schemas
    assert "web" not in model.prompt and "search_knowledge" not in model.prompt
    assert "nhân viên tư vấn hành khách" in model.prompt
    assert "toàn bộ cuộc hội thoại" in model.prompt
    assert {"read_summary", "read_outline"}.isdisjoint(schemas)
    for name in ("read",):
        assert name not in model.prompt
        assert schemas[name]["required"] == ["refs"]
        assert list(schemas[name]["properties"]) == ["refs"]
        assert schemas[name]["additionalProperties"] is False
    assert schemas["search_knowledge"]["required"] == ["queries"]
    props = schemas["search_knowledge"]["properties"]
    assert "query" not in props and props["queries"]["items"]["type"] == "string"
    desc = next(f["description"] for f in model.functions if f["name"] == "search_knowledge")
    assert "Mỗi truy vấn phải là một câu hoàn chỉnh" in desc
    assert "Truy vấn đầu tiên diễn đạt đầy đủ" in desc and "độc lập" in desc
    assert "Chỉ tra bằng từ khóa" not in model.prompt
    assert "nhiều truy vấn" in desc and "đồng nghĩa" in desc and "loại vật phẩm" in desc
    for name in ("search_knowledge", "calculate_baggage"):
        assert not {"guidance", "level", "segment_id"} & schemas[name]["properties"].keys()


def test_query_without_baggage_kind_keeps_scopes_separate():
    lib = library(
        hit(baggage_scope="cabin"), hit(chunk_id="b", baggage_scope="checked"),
        hit(chunk_id="c", baggage_scope="not_applicable"),
        hit(chunk_id="d", public_for_llm=False),
    )
    model = Fake([Call("research", {"questions": ["pin"]})], finish())
    BaggageAgent(model, lib).ask("Mang pin sao cho đúng?")
    query = lib.search.call_args.args[0]
    assert query.baggage_type is None and query.level == "auto"
    rows = model.turns[1][1][0]["matches"]
    assert [row["baggage_scope"] for row in rows] == ["cabin", "checked"]
    assert all(row["advisory"] for row in rows)


def test_bad_read_returns_short_recovery_without_raw_arguments():
    model = Fake(
        [Call("read", {"refs": ["C1"], "section_id": "old", "page_radius": 0})],
        finish("Thiếu căn cứ.", "insufficient"),
    )
    lib = library()
    BaggageAgent(model, lib).ask("Đọc thêm")
    assert model.turns[1][1] == [{"error": "Chỉ truyền danh sách refs đã nhận."}]
    lib.read_document.assert_not_called()


def test_batch_preserves_rank_per_query_and_reuses_refs():
    lib = library()
    lib.search.side_effect = [
        SearchResponse(hits=(hit(), hit(chunk_id="b")), retrieval_mode="bm25_only"),
        SearchResponse(hits=(hit(chunk_id="b"), hit(chunk_id="c")), retrieval_mode="bm25_only"),
    ]
    terms = ["bánh mì", "thực phẩm", "bánh mì"]
    call = Call("research", {"questions": terms, "carrier": "VJ"})
    model = Fake([call], [call], finish())
    answer = BaggageAgent(model, lib, top_k=2).ask("Vietjet cho mang bánh mì không?")
    assert [q["query"] for q in answer.searches] == terms[:2]
    assert all(c.args[0].carrier == "VJ" and c.args[0].top_k == 2 for c in lib.search.call_args_list)
    assert lib.search.call_count == 2
    first, repeated = (turn[1][0] for turn in model.turns[1:])
    assert [r["ref"] for r in first["matches"]] == ["C1", "C2", "C3"]
    assert first["by_query"] == {"bánh mì": ["C1", "C2"], "thực phẩm": ["C2", "C3"]}
    assert repeated["repeated"] and repeated["refs"] == ["C1", "C2", "C3"]
    assert "notice" not in first
    assert repeated["notice"] == "Tìm thấy 3 kết quả. Không có nội dung mới."


def test_repeat_notice_counts_distinct_passages_and_does_not_hide_new_or_skipped_hits():
    lib = library(hit(), hit(chunk_id="b"))
    sources = Sources(lib, Trip(), 3, None)
    sources.search(Query(queries=["pin"]))
    duplicate = sources.search(Query(queries=["pin", "pin dự phòng"]))
    assert duplicate["notice"] == "Tìm thấy 2 kết quả. Không có nội dung mới."
    lib.search.return_value = SearchResponse(
        hits=(hit(), hit(chunk_id="c")), retrieval_mode="bm25_only"
    )
    mixed = sources.search(Query(queries=["pin", "sạc"]))
    assert "notice" not in mixed and mixed["matches"][1]["ref"] == "C3"
    sources.remaining = 0
    lib.search.return_value = SearchResponse(
        hits=(hit(), hit(chunk_id="d")), retrieval_mode="bm25_only"
    )
    limited = sources.search(Query(queries=["thiết bị"]))
    assert "notice" not in limited and "skipped" in limited["matches"][-1]


def test_empty_search_is_not_reported_as_already_seen():
    sources = Sources(library(), Trip(), 3, None)
    query = Query(queries=["pin"])
    assert "notice" not in sources.search(query)
    assert "notice" not in sources.search(query)


@pytest.mark.parametrize("terms", [
    [], ["pin", " "], ["pin", "PNR ABC123"], ["pin", "www.example.org"],
    ["pin", "a" * 261], ["từ"] * 9, "pin",
])
def test_reject_entire_bad_batch_before_search(terms):
    lib = library()
    model = Fake([Call("search_knowledge", {"queries": terms})], "Đã dừng.")
    BaggageAgent(model, lib, strict=False, search_tool="search_knowledge").ask("Tra pin")
    assert "error" in model.turns[1][1][0]
    lib.search.assert_not_called()


def test_duplicate_across_filters_retains_citation_and_only_new_text_costs_budget():
    lib = library(hit(baggage_scope="cabin"))
    sources = Sources(lib, Trip(), 3, None)
    first = sources.search(Query(queries=["Tra cứu A"], baggage_type="cabin"))
    assert first["matches"][0]["text"] == hit().excerpt
    remaining = sources.remaining
    again = sources.search(Query(queries=["Tra cứu B"], scope="airline"))
    assert again["matches"] == [{"ref": "C1", "already_shown": True, "advisory": True}]
    assert sources.refs["C1"].query.baggage_type == "cabin"
    assert sources.refs["C1"].advisory
    assert sources.remaining == remaining
    lib.search.return_value = SearchResponse(
        hits=(hit(version="3", chunk_id="a-v3"), hit(source_id="other", chunk_id="other-a")), retrieval_mode="hybrid"
    )
    fresh = sources.search(Query(queries=["Tra cứu C"]))
    assert [r["ref"] for r in fresh["matches"]] == ["C2", "C3"]
    assert sources.remaining == remaining - 2 * len(hit().excerpt)


def recalled(prompt):
    return json.loads(prompt.split("\n\nDữ liệu phiên: ", 1)[1])["passages"]


@pytest.mark.parametrize("compact", [False, True])
def test_follow_up_includes_original_once_and_keeps_citations(compact):
    model = Fake([search()], finish(), [search()], finish())
    agent = BaggageAgent(model, library(hit()), compact_results=compact)
    session = Session()
    agent.ask("Hỏi về pin.", session)
    reply = agent.ask("Tra lại pin.", session)
    assert model.history == (("Hỏi về pin.", "Xem điều kiện [D1, tr. 12]."),)
    row, = recalled(model.turns[2][0])
    assert row["ref"] == "C1" and row["text"] == hit().excerpt
    assert row["begin"] == r"<\beginchunk{C1}>" and row["end"] == "</endchunk{C1}>"
    assert ("chunk_id" in row) != compact
    assert model.turns[3][1][0]["matches"] == [{"ref": "C1", "already_shown": True}]
    assert model.turns[3][1][0]["notice"] == "Tìm thấy 1 kết quả. Không có nội dung mới."
    assert reply.citations["D1, tr. 12"].chunk_id == "a"
    assert len(reply.searches) == 1


def test_violin_follow_up_recalls_uncited_c7_and_read_results_without_requery():
    docs = tuple(hit(chunk_id=str(n), excerpt=f"Đoạn thử {n}.") for n in range(1, 25))
    lib = library(*docs)
    lib.search.return_value = SearchResponse(hits=docs[:21], retrieval_mode="hybrid")
    lib.neighbours.side_effect = lambda cid: {
        "7": {"previous": docs[21], "next": docs[22]}, "8": {"next": docs[23]}
    }.get(cid, {})
    model = Fake(
        [search()], [Call("read", {"refs": ["C22", "C23", "C24"]})],
        finish("Bạn muốn để đàn ở đâu?", "clarify"),
        finish("Đọc điều kiện đặt ghế [D1, tr. 7] và kích thước [D1, tr. 24]."),
    )
    agent, session = BaggageAgent(model, lib), Session()
    agent.ask("Violin 80 cm của em bay Vietnam Airlines.", session)
    reply = agent.ask("Em muốn mang vào khoang.", session)
    rows = recalled(model.turns[3][0])
    assert len(rows) == 24 and {row["ref"] for row in rows} == {f"C{i}" for i in range(1, 25)}
    assert sum(row["text"] == "Đoạn thử 7." for row in rows) == 1
    assert reply.requests == 1 and not reply.searches
    assert reply.citations["D1, tr. 7"].chunk_id == "7" and reply.citations["D1, tr. 24"].chunk_id == "24"
    lib.search.assert_called_once()


@pytest.mark.parametrize(("size", "count"), [(10, 32), (1500, 30)])
def test_history_prioritizes_cited_passages_and_leaves_space_for_new_ones(size, count):
    docs = tuple(hit(chunk_id=str(i), excerpt=str(i).ljust(size, "x")) for i in range(1, 41))
    lib = library(*docs)
    model = Fake([search()], finish("Xem [D1, tr. 40]."), [search()], finish("Xem thêm [D1, tr. 41]."))
    agent, session = BaggageAgent(model, lib), Session()
    agent.ask("Tra giúp", session)
    lib.search.return_value = SearchResponse(hits=(hit(chunk_id="new"),), retrieval_mode="hybrid")
    answer = agent.ask("Thêm điều kiện nào?", session)
    rows = recalled(model.turns[2][0])
    assert len(rows) == count and rows[0]["ref"] == "C40"
    assert answer.citations["D1, tr. 41"].chunk_id == "new"


@pytest.mark.parametrize("compact", [True, False])
def test_full_context_replaces_old_hits_and_reopens_by_stable_ref(compact):
    docs = tuple(hit(chunk_id=str(i), excerpt=f"Đoạn {i}.") for i in range(1, 44))
    lib = library(*docs)
    lib.search.side_effect = [
        SearchResponse(hits=docs[:25] + docs[26:27], retrieval_mode="hybrid"),
        SearchResponse(hits=docs[27:], retrieval_mode="hybrid"),
    ]
    lib.neighbours.side_effect = lambda cid: {"next": docs[25]} if cid == "25" else {}
    model = Fake(
        [search()], [Call("read", {"refs": ["C26"]})], "Xem [D1, tr. 27].",
        [search()], [Call("read", {"refs": ["C25"]})], "Xem [D1, tr. 25] và [D1, tr. 43].",
    )
    agent = BaggageAgent(model, lib, strict=False, max_requests=3, compact_results=compact)
    session = Session()
    agent.ask("Hỏi trước.", session)
    answer = agent.ask("Còn trường hợp này?", session)
    assert len(recalled(model.turns[3][0])) == 27
    refreshed = json.loads(model.refreshed.split("\n\nDữ liệu phiên: ")[1])
    assert set(refreshed["archived_refs"]) == {"C23", "C24", "C25"}
    assert [r["ref"] for r in refreshed["passages"][:2]] == ["C27", "C26"]
    final = recalled(model.turns[-1][0])
    refs = {r["ref"] for r in final}
    assert len(final) == len(refs) == 40
    assert {"C25", "C26", "C27", "C43"} <= refs
    assert {f"C{i}" for i in range(28, 44)} <= refs
    assert sum(r["text"] == "Đoạn 25." for r in final) == 1
    assert answer.citations["D1, tr. 25"].chunk_id == "25" and "D1, tr. 43" in answer.citations
    assert session.history[-1][0] == "Còn trường hợp này?"


def test_reclaim_characters_is_atomic_and_preserves_cited_and_reused_evidence():
    docs = [hit(chunk_id=str(i), excerpt=str(i).ljust(1500, "x")) for i in range(1, 32)]
    lib = library(*docs)
    src = Sources(lib, Trip(), 3, None)
    src.search(Query(queries=["Tra cứu."]))
    follow = Sources(lib, Trip(), 3, None, memory=src.snapshot({"D1, tr. 30": src.refs["C30"]}))
    rows = follow.restore()
    assert len(rows) == 30 and "C31" in follow.archived
    q = follow.refs["C30"].query
    follow.add([docs[28]], q, None)
    assert "skipped" in follow.add([hit(chunk_id="huge", excerpt="x"*60001)], q, None)[0]
    assert len(rows) == 30 and follow.remaining == 15000
    fresh, = follow.add([hit(chunk_id="extra", excerpt="y"*17500)], q, None)
    assert fresh["ref"] == "C32" and follow.remaining == 500
    assert len(rows) == 28 and {"C29", "C30", "C32"} <= follow.refs.keys()
    assert {"C27", "C28", "C31"} == follow.archived.keys()
    assert follow.add([docs[30]], q, None)[0]["ref"] == "C31"
    assert "C31" not in follow.archived


def test_read_handle_and_query_budget_survive_independently():
    lib = library(hit(), hit(chunk_id="b", excerpt="B"))
    lib.search.return_value = SearchResponse(
        hits=(hit(),), retrieval_mode="hybrid",
        navigation={"a": {"section_id": "ch1", "section_title": "Thông tin"}},
    )
    lib.read_document.side_effect = lambda cid, **kwargs: (
        (hit(chunk_id="b", excerpt="B"),) if kwargs.get("section_id") == "ch1" else (hit(),)
    )
    def batch(prefix):
        return Call("research", {"questions": [f"{prefix} {i}" for i in range(8)]})

    model = Fake(
        [batch("một")], finish(),
        [batch("hai"), Call("read", {"refs": ["H1"]})],
        [Call("read", {"refs": ["C2"]})], finish("Thêm [D1, tr. 13]."),
    )
    agent, session = BaggageAgent(model, lib, document_context=False), Session()
    agent.ask("Hỏi", session)
    reply = agent.ask("Đọc tiếp", session)
    row, = recalled(model.turns[2][0])
    assert (row["section_title"], row["section_ref"]) == ("Thông tin", "H1")
    assert row["pages_ref"] == {"page_start": 12, "page_end": 12}
    assert len(reply.searches) == 8 and lib.search.call_count == 16
    section = model.turns[-2][1][1]["sections"][0]
    assert section["chunks"][0]["ref"] == "C2" and "passages" not in section
    assert model.turns[-1][1][0]["matches"][0]["text"] == "B"
    assert reply.citations["D1, tr. 13"].chunk_id == "b"


@pytest.mark.parametrize("change", [
    {"version": "3"}, {"source_id": "other"}, {"public_for_llm": False},
    {"effective_status": "expired"}, {"baggage_scope": "checked"}, {"carriers": ("VJ",)},
])
def test_invalidated_passage_and_historical_ref_are_not_sent(change):
    lib = library(hit())
    model = Fake([search(carrier="VN")], finish(), finish(), finish("Cần kiểm tra.", "insufficient"))
    agent, session = BaggageAgent(model, lib), Session()
    agent.ask("Tra giúp", session)
    lib.read_document.side_effect = None
    lib.read_document.return_value = (hit(**change, excerpt="NO"),)
    reply = agent.ask("Xác nhận lại", session)
    assert model.turns[2][0] == "Xác nhận lại" and "D1, tr. 12" not in repr(model.history)
    assert "error" in model.turns[3][1][0] and not reply.citations


def test_trip_change_rejects_old_refs_and_never_recycles_numbers():
    lib = library(hit(), hit(chunk_id="b"))
    lib.search.side_effect = [
        SearchResponse(hits=(hit(),), retrieval_mode="hybrid"),
        SearchResponse(hits=(hit(chunk_id="b"), hit()), retrieval_mode="hybrid")
    ]
    model = Fake([search()], finish(), [Call("read", {"refs": ["C1"]}), search()],
                 finish("Đổi hãng [D1, tr. 13]."))
    agent, session = BaggageAgent(model, lib), Session()
    agent.ask("Hãng cũ", session)
    session.trip = Trip.model_validate({"segments": [{"segment_id": "leg", "operating_carrier": "VJ"}]})
    reply = agent.ask("Đổi chuyến", session)
    assert "passages" not in model.turns[2][0] and "D1, tr. 12" not in repr(model.history)
    assert "error" in model.turns[-1][1][0]
    assert [r["ref"] for r in model.turns[-1][1][1]["matches"]] == ["C2", "C1"]
    assert reply.citations["D1, tr. 13"].chunk_id == "b"


def test_failed_turn_rolls_back_memory_and_web_passages_never_replay():
    web = Mock()
    web.search.return_value = [WebHit("Trang", "https://example.org", "web-snippet")]
    model = Fake(
        [Call("search_web", {"query": "terms"}), search()], finish("Xem [W1] [D1, tr. 12]."),
        [search()], [search()], finish("Lại [D1, tr. 12]."),
    )
    lib = library(hit())
    agent, session = BaggageAgent(model, lib, web=web, max_requests=2), Session()
    agent.ask("Lượt đầu", session)
    original = session.memory
    lib.search.return_value = SearchResponse(hits=(hit(chunk_id="b"),), retrieval_mode="hybrid")
    with pytest.raises(ModelError):
        agent.ask("Lỗi", session)
    assert session.memory is original and session.memory.web_serial == 1
    reply = agent.ask("Tiếp", session)
    assert "web-snippet" not in model.turns[-1][0] and "[W1]" not in repr(model.history)
    assert reply.citations["D1, tr. 12"].chunk_id == "a"


def test_old_unused_passages_age_out_but_preserve_identity_on_retrieval():
    model = Fake([search()], finish(), *[finish("Hỏi thêm?", "clarify") for _ in range(5)],
                 [search()], finish())
    agent, session = BaggageAgent(model, library(hit())), Session()
    agent.ask("Tra", session)
    for _ in range(5):
        agent.ask("Tiếp", session)
    agent.ask("Tìm lại", session)
    assert model.turns[-2][0] == "Tìm lại"
    assert model.turns[-1][1][0]["matches"][0]["ref"] == "C1"


def test_preview_reuses_grounded_references_but_not_provider_markup():
    model = Fake([search()], "Xem [D1, tr. 12]. <｜DSML｜tool_calls>R32", "Đọc tiếp [D1, tr. 12].")
    agent, session = BaggageAgent(model, library(hit()), strict=False), Session()
    agent.ask("Tra", session)
    result = agent.ask("Tiếp", session)
    assert model.history == (("Tra", "Xem [D1, tr. 12]."),)
    assert result.citations["D1, tr. 12"].chunk_id == "a"


def test_budget_counts_distinct_queries_across_batches():
    lib = library()
    lib.search.side_effect = lambda q: SearchResponse(
        hits=(hit(chunk_id=q.query_text),), retrieval_mode="bm25_only"
    )
    sources = Sources(lib, Trip(), 3, None)
    sources.search(Query(queries=[f"pin {i}" for i in range(6)]))
    batch = Query(queries=["pin 0", "pin 6", "pin 7", "pin 8", "pin 8", "pin 1"])
    partial = sources.search(batch)
    assert partial["by_query"] == {
        "pin 0": ["C1"], "pin 6": ["C7"], "pin 7": ["C8"], "pin 1": ["C2"]
    }
    assert [row["ref"] for row in partial["matches"]] == ["C7", "C8"]
    assert partial["skipped_queries"] == ["pin 8"] and "8" in partial["notice"]
    assert "error" not in partial
    cached = sources.search(batch)
    assert cached["repeated"] and cached["refs"] == ["C1", "C7", "C8", "C2"]
    assert cached["skipped_queries"] == ["pin 8"]
    exhausted = sources.search(Query(queries=["pin 1"], carrier="VJ"))
    assert exhausted["skipped_queries"] == ["pin 1"]
    assert "repeated" not in exhausted and exhausted["matches"] == []
    assert "skipped_queries" not in sources.search(Query(queries=["pin 1"]))
    assert [c.args[0].query_text for c in lib.search.call_args_list] == [
        f"pin {i}" for i in range(8)
    ]
    assert len(sources.trace) == 8


def test_preserve_booking_context_in_conversation_but_mask_identifiers():
    for message in ("Cùng mã đặt chỗ Vietjet.", "Hai mã đặt chỗ khác nhau.", "Chưa có mã đặt chỗ."):
        assert redact(message) == message
    assert redact("Mã đặt chỗ của tôi là AB12CD, đi cùng nhau.") == (
        "Mã đặt chỗ của tôi là …, đi cùng nhau."
    )
    assert redact("PNR: abcdef, hộ chiếu B1234567.") == "PNR: …, hộ chiếu …."
    assert redact("Mã đặt chỗ Vietjet là ABC123.") == "Mã đặt chỗ Vietjet là …."
    assert redact("Mã đặt chỗ 2 người") == "Mã đặt chỗ 2 người"
    model = Fake("Bạn đặt chung không?", "Đã rõ.")
    agent = BaggageAgent(model, library(), strict=False)
    session = Session()
    agent.ask("Cùng mã đặt chỗ Vietjet. PNR ABC123", session)
    agent.ask("Có, cả hai.", session)
    assert model.history == (("Cùng mã đặt chỗ Vietjet. PNR …", "Bạn đặt chung không?"),)
    assert model.turns[-1][0] == "Có, cả hai."


@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("context", [False, True])
def test_context_and_compact_projection_are_independent(compact, context):
    lib = library()
    lib.search.return_value = SearchResponse(
        hits=(hit(carriers=("VJ",)), hit(chunk_id="b"), hit(chunk_id="c", public_for_llm=False)),
        retrieval_mode="hybrid",
        navigation={k: {"section_id": "part2", "section_title": "Mục 2",
                         "section_summary": "Tóm tắt mục"} for k in "abc"},
    )
    lib.read_summary.return_value = {"summary": "Tóm tắt mẫu"}
    lib.read_outline.return_value = [
        {"section_id": f"part{i}", "title": f"Mục {i}"} for i in range(1, 5)
    ]
    model = Fake([search()], finish())
    trace = []
    agent = BaggageAgent(
        model, lib, trace=trace.append, compact_results=compact, document_context=context
    )
    answer = agent.ask("Tra điều kiện")
    data = model.turns[1][1][0]
    row = data["matches"][0]
    assert len(data["matches"]) == 2
    assert row["text"] == hit().excerpt and row["advisory"]
    if compact:
        assert "hãng VJ" in row["scope"] and "xách tay" in row["scope"]
        assert hit().title in row["source"] and hit().locator in row["source"]
    else:
        assert row["carriers"] == ["VJ"]
    assert row["section_ref"]
    assert row["pages_ref"] == {"page_start": 12, "page_end": 12}
    assert ("chunk_id" in row) != compact
    event = next(event for event in trace if event.get("request") == 2)
    assert event["input"][0]["matches"][0]["chunk_id"] == answer.citations["D1, tr. 12"].chunk_id
    assert event.get("model_input", event["input"]) == [data]
    assert lib.read_summary.call_count == int(context)
    lib.read_outline.assert_not_called()
    assert "documents" not in data
    assert row["doc_ref"] == "D1" and row["section_ref"] == "H1"
    assert ("doc_summary" in row) == ("section_summary" in row) == context
    if context:
        assert row["doc_summary"] == "Tóm tắt mẫu"
        assert row["section_summary"] == "Tóm tắt mục"
        assert "doc_summary" not in data["matches"][1]


def test_context_with_summary_only_and_no_remaining_budget():
    lib = library(hit())
    lib.read_summary.return_value = {"summary": "Hướng dẫn"}
    sources = Sources(lib, Trip(), 1, None)
    response = sources.search(Query(queries=["pin"]))
    assert response["matches"][0]["doc_summary"] == "Hướng dẫn"
    assert response["matches"][0]["doc_ref"] == "D1"
    lib.read_outline.assert_not_called()
    sources = Sources(lib, Trip(), 1, None)
    sources.remaining = len(hit().excerpt)
    result = sources.search(Query(queries=["pin"]))
    assert result["matches"][0]["text"] == hit().excerpt
    assert "documents" not in result and sources.remaining == 0


def test_default_research_only_advertises_questions_and_preserves_per_question_results():
    one = "Bình CO₂ 16 g có được ký gửi trên Vietnam Airlines không?"
    two = "Có được sử dụng bình CO2 16 g không?"
    args = {"questions": [one, two], "carrier": "VN", "country": "VN"}
    model = Fake([Call("research", args)], finish())
    lib = library(hit())
    agent = BaggageAgent(model, lib, top_k=3)
    agent.ask("Tôi đi Vietnam Airlines và có hai bình CO₂.")
    schemas = {f["name"]: f["parametersJsonSchema"] for f in model.functions}
    assert "search_knowledge" not in schemas
    schema = schemas["research"]
    assert schema["required"] == ["questions"]
    assert "queries" not in schema["properties"]
    assert "segment_id" not in schema["properties"]
    assert "segment_id" in declaration("research", segments=("A", "B"))["parametersJsonSchema"]["required"]
    q1, q2 = (call.args[0] for call in lib.search.call_args_list)
    assert q1.query_text == "Bình CO2 16 g có được ký gửi không?"
    assert q2.query_text == two
    assert all(q.top_k == 3 and q.carrier == q.country == "VN" for q in (q1, q2))
    assert q1.reliable_aliases_only
    result = model.turns[1][1][0]
    assert result["by_query"] == {one: ["C1"], two: ["C1"]}
    assert len(result["matches"]) == 1


def test_research_cache_keeps_filters_and_qualifiers_distinct():
    lib = library(hit())
    question = "Bình CO₂ 16 g có được ký gửi không?"
    same = "BÌNH CO2 16 g có được ký gửi không."
    different = "Bình CO2 16 g không có van có được ký gửi không?"
    terms = [question, same, different]
    model = Fake(
        [Call("research", {"questions": terms, "carrier": "VN"})],
        [Call("research", {"questions": [same], "carrier": "VN"})],
        [Call("research", {"questions": [question], "carrier": "VJ"})],
        finish(),
    )
    BaggageAgent(model, lib, search_tool="research").ask("Tôi muốn kiểm tra hai hãng.")
    assert [c.args[0].carrier for c in lib.search.call_args_list] == ["VN", "VN", "VJ"]
    assert model.turns[2][1][0]["repeated"]
    assert lib.search.call_args_list[1].args[0].query_text == different


@pytest.mark.parametrize("args", [
    {"queries": ["Được ký gửi không?"]},
    {"query": "Được ký gửi không?"},
    {"questions": []},
    {"questions": ["a"] * 9},
    {"questions": ["a" * 513]},
    {"questions": ["abc", "PNR ABC123"]},
    {"questions": ["abc", "https://example.org"]},
])
def test_research_invalid_input_never_reaches_library(args):
    lib = library()
    model = Fake([Call("research", args)], finish("Chưa rõ.", "insufficient"))
    BaggageAgent(model, lib, search_tool="research").ask("Có mang được không?")
    assert "error" in model.turns[1][1][0]
    lib.search.assert_not_called()


def test_research_never_executes_unadvertised_tool_or_silently_drops_scope():
    lib = library()
    model = Fake([Call("search_knowledge", {"queries": ["pin"]})])
    with pytest.raises(ModelError):
        BaggageAgent(model, lib).ask("Thử")
    lib.search.assert_not_called()
    with pytest.raises(ValueError):
        BaggageAgent(model, lib, search_tool="invalid")


def test_research_retains_comparisons_unfiltered_carriers_and_booking_dates():
    items = [
        "Vietnam Airlines và Vietjet có cho mang nhạc cụ không?",
        "Vé mua ngày 10/1/2027 có được đổi hạn mức không?",
        "Hành khách bay ngày 10/1/2027 có được mang nhạc cụ không?",
        "Loại nào được miễn phí trên Vietjet?",
    ]
    lib = library(hit())
    model = Fake(
        [Call("research", {"questions": items[:3], "flight_date": "2027-01-10", "carrier": "VN"})],
        [Call("research", {"questions": items[3:]})],
        finish(),
    )
    BaggageAgent(model, lib, search_tool="research").ask("Tôi bay ngày 10/1/2027.")
    queries = [c.args[0] for c in lib.search.call_args_list]
    assert [q.query_text for q in queries] == [
        *items[:2], "Hành khách bay có được mang nhạc cụ không?", items[3]
    ]
    assert queries[2].flight_date == date(2027, 1, 10)
    assert queries[3].carrier is None


def test_research_does_not_repeat_carrier_noun():
    lib = library(hit())
    call = Call("research", {
        "questions": ["Hai vé riêng cùng hãng Vietjet có được chuyển thẳng không?"],
        "carrier": "VJ",
    })
    BaggageAgent(Fake([call], finish()), lib, search_tool="research").ask("Vietjet")
    assert lib.search.call_args.args[0].query_text == "Hai vé riêng cùng hãng có được chuyển thẳng không?"


def test_research_never_relaxes_a_known_segment_or_mixes_arrival_country():
    lib = library(hit())
    trip = Trip.model_validate({"segments": [{
        "segment_id": "leg", "origin": {"country": "VN"}, "destination": {"country": "TW"},
        "operating_carrier": "VN",
    }]})
    model = Fake(
        [Call("research", {"questions": ["Được ký gửi không?"], "country": "TW"})],
        [Call("research", {"questions": ["Được ký gửi không?"], "scope": "regulation"}),
         Call("research", {"questions": ["Có cần khai báo không?"], "scope": "customs"})],
        finish(),
    )
    BaggageAgent(model, lib, search_tool="research").ask("Tôi bay đi Đài Bắc.", Session(trip=trip))
    assert "error" in model.turns[1][1][0]
    assert [c.args[0].country for c in lib.search.call_args_list] == ["VN", "TW"]


@pytest.mark.parametrize("date_arg", ["2026", "2030-01-11"])
def test_research_ignores_invented_date_and_preserves_ticket_date(date_arg):
    call = Call("research", {"questions": ["Gộp ký gửi được không?"], "flight_date": date_arg})
    for trip, day in [
        (Trip(), None),
        (Trip.model_validate({"segments": [{"segment_id": "A", "departure_date": "2027-03-01"}]}),
         date(2027, 3, 1)),
    ]:
        lib = library(hit())
        session = Session(trip=trip, history=[("Tôi đi ba người.", "Bạn bay ngày 11/1/2030?")])
        model = Fake([call], finish())
        BaggageAgent(model, lib, search_tool="research").ask("Vietjet, mỗi người 20 kg", session)
        assert lib.search.call_args.args[0].flight_date == day


def test_research_accepts_date_from_earlier_passenger_turn():
    lib = library(hit())
    call = Call("research", {"questions": ["Gộp ký gửi được không?"], "flight_date": "2027-04-05"})
    session = Session(history=[("Bay ngày 5/4/2027.", "Hãng nào ạ?")])
    BaggageAgent(Fake([call], finish()), lib, search_tool="research").ask("Vietjet", session)
    assert lib.search.call_args.args[0].flight_date == date(2027, 4, 5)


@pytest.mark.parametrize("cap", [Capability.AGENT, Capability.CHECK, Capability.ALLOWANCE])
def test_single_service_exposes_only_its_tools_and_guides(cap):
    model = Fake(finish("Bạn bay chuyến nào?", "clarify"))
    lib = library()
    BaggageAgent(model, lib, web=Mock()).ask("Tôi cần kiểm tra hành lý.", capability=cap)
    tools = {f["name"]: f["parametersJsonSchema"]["properties"] for f in model.functions}
    assert ("search_web" in tools) == (cap == Capability.AGENT)
    assert ("calculate_baggage" in tools) == (cap != Capability.CHECK)
    assert ("checked_items" in tools["finish"]) == (cap != Capability.ALLOWANCE)
    assert ("calculation" in tools["finish"]["kind"]["enum"]) == (cap != Capability.CHECK)
    assert ("customs" in tools["research"]["scope"]["enum"]) == (cap == Capability.AGENT)
    assert ("minimum_transfer_kg" in model.prompt) == (cap == Capability.ALLOWANCE)
    assert ("Wh từ mAh" in model.prompt) == (cap == Capability.CHECK)


def test_hidden_tools_and_internal_guides_cannot_be_requested_by_name():
    lib = library()
    session = Session()
    model = Fake([Call("calculate_baggage", {"baggage_type": "cabin"})])
    with pytest.raises(ModelError, match="không khả dụng"):
        BaggageAgent(model, lib).ask("Thử", session, capability=Capability.CHECK)
    assert not session.history
    model = Fake([search(guidance="dangerous-goods"), search(scope="customs")],
                 finish("Bạn bay hãng nào?", "clarify"))
    BaggageAgent(model, lib).ask("Thử", capability=Capability.ALLOWANCE)
    assert all("ngoài phạm vi" in row["error"] for row in model.turns[1][1])
    lib.for_capability.return_value.search.assert_not_called()
