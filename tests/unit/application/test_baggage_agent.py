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
from flight_baggage_agent.application.ports.language_model import ModelError
from flight_baggage_agent.application.ports.retriever import SearchResponse
from flight_baggage_agent.application.queries.agent_tools import TOOLS, declaration
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.trip import Trip
from flight_baggage_agent.domain.services.packing import Limits, Piece, assess


class Fake:
    def __init__(self, *steps):
        self.steps = iter(steps)
        self.turns = []
        self.choices = []

    def start(self, prompt, functions):
        self.prompt = prompt
        self.functions = functions
        return self

    def step(self, question, results, *, tool_choice):
        self.choices.append(tool_choice)
        self.turns.append((question, results))
        return next(self.steps)


def finish(answer="Xem điều kiện [S1].", kind="policy", **args):
    return [Call("finish", {"kind": kind, "answer": answer, **args})]


def search(**args):
    return Call("search_knowledge", {"query": "power bank", "baggage_type": "cabin", **args})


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
    return Evidence(**{**fields, **changes})


def library(*entries):
    lib = Mock()
    lib.search.return_value = SearchResponse(hits=entries, retrieval_mode="bm25_only")
    return lib


def test_parallel_search_original_question_and_complete_prose():
    text = "Tôi muốn mang theo và sử dụng, có được không?"
    reply = "Trả lời trực tiếp [S1].\n\nMột chi tiết cần chú ý."
    model = Fake([search(), search(query="pin"), search()], finish(reply))
    lib = library(hit(verification_status="preliminary"))
    result = BaggageAgent(model, lib).ask(text)
    assert json.loads(model.turns[0][0])["question"] == text
    assert "classify-baggage" not in model.prompt
    assert lib.search.call_count == 2
    assert model.turns[1][1][2]["repeated"]
    assert model.turns[1][1][1]["matches"][0] == {"ref": "S1", "already_shown": True}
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
    lib.neighbours.return_value = (denied, hit(chunk_id="c"))
    m = Fake([search()], [Call("read_document", {"ref": "S1"})], finish("Nguồn [S2]."))
    a = BaggageAgent(m, lib).ask("Kiểm tra", Session(trip))
    q = lib.search.call_args.args[0]
    assert q.carrier == "VJ" and q.country == "VN" and q.flight_date == date(2026, 12, 21)
    assert "NEVER SEND" not in str(m.turns) and a.citations["S2"].chunk_id == "c"


@pytest.mark.parametrize(
    "text", ["Không có dẫn chứng", "[S2]", "[S1] https://other.example", "[0]", "[S1] [S9]"]
)
def test_citation_validation_never_displays_bad_draft(text):
    model = Fake([search()], finish(text), finish())
    result = BaggageAgent(model, library(hit())).ask("Kiểm tra")
    assert "error" in model.turns[2][1][0]
    assert result.text == "Xem điều kiện [S1]." and result.requests == 3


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
    assert "Thêm kiện A" in model.turns[2][0]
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
    model = Fake([Call("search_web", {"query": "terms of carriage"})], finish())
    result = BaggageAgent(model, library(), web=web).ask("Kiểm tra")
    assert result.citations["S1"].advisory and result.searches[0]["mode"] == "web"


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
    assert not json.loads(model.turns[2][0])["history"]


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
        "Xem [S1] và [S99]. Xem https://example.org/other.",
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
    assert set(answer.citations) == ({"S1"} if "[S1]" in draft else set())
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
    assert json.loads(model.turns[-1][0])["history"] == [["Thêm kiện", "Xong."]]


def test_preview_does_not_discard_legacy_finish_when_metadata_invalid():
    model = Fake([Call("finish", {"answer": "Dữ liệu thử [S9].", "unexpected": 1}), search()])
    lib = library()
    answer = BaggageAgent(model, lib, strict=False, max_requests=1).ask("Thử")
    assert answer.text == "Dữ liệu thử [S9]." and not answer.citations
    assert model.choices == ["none"]
    lib.search.assert_not_called()


def test_preview_unexpected_last_tool_reports_name_without_side_effects():
    session = Session()
    first = Call("update_baggage", {"name": "A", "baggage_type": "checked"})
    lib = library()
    model = Fake([first], [search()])
    with pytest.raises(ModelError, match="Lượt 2.*search_knowledge"):
        BaggageAgent(model, lib, strict=False, max_requests=2).ask("Thử", session)
    assert model.choices == ["auto", "none"]
    assert not session.pieces and not session.history
    lib.search.assert_not_called()


def test_preview_reports_tool_errors_to_model_and_still_accepts_prose():
    lib = library()
    model = Fake(
        [Call("search_web", {"query": "terms"}), Call("unknown", {})] + [search()] * 8,
        "Chưa đủ dữ kiện.",
    )
    answer = BaggageAgent(model, lib, strict=False, max_requests=2).ask("Thử")
    assert answer.text == "Chưa đủ dữ kiện."
    results = model.turns[1][1]
    assert len(results) == 10 and all("error" in results[i] for i in (0, 1, 8, 9))
    lib.search.assert_called_once()
