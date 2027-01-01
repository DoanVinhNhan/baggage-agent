"""Replay LLM responses. Never send an actual prompt, even when a key is set."""

import json
import runpy
import sys
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from pydantic import ValidationError

from flight_baggage_agent.application.orchestrators.retrieval_executor import execute_plan
from flight_baggage_agent.application.orchestrators.retrieval_planner import (
    PlanningError,
    RetrievalPlanner,
)
from flight_baggage_agent.application.ports.language_model import InvalidExtraction, ModelError
from flight_baggage_agent.application.ports.retriever import SearchResponse
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.input import AgentInput
from flight_baggage_agent.domain.models.retrieval import RetrievalPlan
from flight_baggage_agent.interfaces.cli.input_normalizer import (
    build_normalizer,
    build_query_generator,
)

ROOT = Path(__file__).resolve().parents[3]
CATALOG = ROOT / "data/processed/ontology/ontology_v0.json"
TEXT = "Sữa rửa mặt 75 ml xách tay được không? Tôi đã bỏ kéo ra."
VI = "Dung tích mỗi chai sữa rửa mặt mang theo trong khoang khách"
EN = "Carry-on container limits for facial cleansers"
BROADER = "Limits for liquids, aerosols and gels in cabin baggage"
EMPTY = SearchResponse(hits=(), retrieval_mode="bm25_only")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    for name in ("GEMINI_API_KEY", "GEMINI_INPUT_MODEL", "GEMINI_QUERY_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(httpx.Client, "send", Mock(side_effect=AssertionError("Offline only")))


@pytest.fixture
def reply():
    return {
        "intent": "check_cabin_item",
        "items": [
            {
                "item_id": "item-1",
                "raw_name": "Sữa rửa mặt",
                "normalized_name": "sữa rửa mặt",
                "classifications": [
                    {
                        "category_id": "liquids_gels_creams",
                        "subtype_id": "toiletry_liquid_gel",
                        "confidence": 0.9,
                    },
                    {
                        "category_id": "perfume_cosmetics",
                        "subtype_id": "skincare",
                        "confidence": 0.95,
                    },
                ],
                "liquid": {"container_volume_ml": {"value": 75, "raw_value": "75 ml"}},
            }
        ],
        "unresolved_mentions": [],
        "search_needs": [
            {"purpose": "volume", "item_id": "item-1", "vi": VI, "en": EN, "broader": BROADER}
        ],
    }


def split(reply):
    first = dict(reply)
    second = {"search_needs": first.pop("search_needs")} if "search_needs" in first else {}
    return first, second


def plan_from(reply, **fields):
    first, second = split(reply)
    llm, query = Mock(), Mock()
    llm.generate.return_value = json.dumps(first, ensure_ascii=False)
    query.generate.return_value = json.dumps(second, ensure_ascii=False)
    reader = build_normalizer(CATALOG, model=llm)
    turn = AgentInput(conversation_id="private-id", raw_text=TEXT, **fields)
    try:
        plan = RetrievalPlanner(top_k=3).plan_turn(turn, reader, build_query_generator(model=query))
    except PlanningError:
        query.generate.assert_not_called()
        raise
    finally:
        llm.generate.assert_called_once()
        assert query.generate.call_count <= 1
    inp = llm.generate.call_args.kwargs
    assert json.loads(inp["message"]) == {"raw_text": TEXT, "locale": "vi-VN"}
    assert "search_needs" not in str(inp["schema"])
    assert "plan-baggage-queries" not in inp["instructions"]
    query.generate.assert_called_once()
    return plan, query.generate.call_args.kwargs


def test_separate_models_write_and_validate_queries(reply, monkeypatch):
    monkeypatch.setattr(
        "flight_baggage_agent.application.orchestrators.retrieval_planner.item_terms",
        Mock(side_effect=AssertionError("No template fallback")),
    )
    plan, payload = plan_from(reply)
    message = json.loads(payload["message"])
    assert message["intent"] == "check_cabin_item" and message["baggage_type"] == "cabin"
    (item,) = message["items"]
    assert item["item_id"] == "item-1" and item["normalized_name"] == "sữa rửa mặt"
    assert len(item["classifications"]) == 2
    assert str(item["liquid"]["container_volume_ml"]) == "75"
    for forbidden in (
        "private-id",
        "raw_text",
        "raw_name",
        "raw_value",
        "kéo",
        "confidence",
        "locale",
    ):
        assert forbidden not in payload["message"]
    assert list(payload["schema"]["properties"]) == ["search_needs"]
    assert payload["schema"]["required"] == ["search_needs"]
    searches = payload["schema"]["properties"]["search_needs"]
    assert "minItems" not in searches and "maxItems" not in searches
    assert searches["items"]["required"] == ["purpose", "vi", "en"]
    assert set(searches["items"]["properties"]) == {
        "item_id",
        "baggage_id",
        "purpose",
        "vi",
        "en",
        "broader",
    }
    skill = ROOT / "src/flight_baggage_agent/application/skills/plan-baggage-queries/SKILL.md"
    assert skill.read_text(encoding="utf-8") == payload["instructions"]
    assert plan.normalized_input.items[0].liquid.container_volume_ml.value == 75
    need, policy = plan.needs
    assert policy.purpose == "airline_policy" and policy.item_id == need.item_id
    assert all(
        q.carrier is None and q.doc_categories == ("airline_policy",) for q in policy.queries
    )
    assert [q.query_text for q in policy.queries] == [VI, EN]
    assert need.purpose == "volume" and need.item_id == "item-1"
    assert [q.query_text for q in need.queries] == [VI, EN]
    assert need.broader_query.query_text == BROADER
    assert all(q.baggage_type == "cabin" and q.top_k == 3 for q in need.all_queries)
    assert RetrievalPlan.model_validate_json(plan.model_dump_json()) == plan


@pytest.mark.parametrize(
    "change",
    [
        {"purpose": "freeform"},
        {"item_id": "removed"},
        {"baggage_id": "bag-1"},
        {"vi": "    "},
        {"vi": "a" * 321},
        {"vi": TEXT},
        {"en": VI.upper()},
        {"en": None},
        {"purpose": "transit"},
        {"purpose": "import"},
        {"purpose": "piece_limits"},
        {"country": "US"},
        {"top_k": 50},
        {"carrier": "VJ"},
        {"segment_id": "override"},
        {"baggage_type": "checked"},
        {"doc_categories": ["airline_policy"]},
        {"vi": "PNR XYZ123"},
        {"broader": "Test user@example.com"},
    ],
)
def test_untrusted_drafts_are_rejected(reply, change):
    reply["search_needs"][0].update(change)
    with pytest.raises(InvalidExtraction):
        plan_from(reply)


@pytest.mark.parametrize("case", ["missing", "empty", "extra", "forged", "incomplete", "limit"])
def test_invalid_output_never_uses_template_or_retry(reply, case):
    if case == "missing":
        del reply["search_needs"]
    elif case == "empty":
        reply["search_needs"] = []
    elif case == "extra":
        reply["original_input"] = {"raw_text": TEXT}
    elif case == "forged":
        reply["items"][0]["classifications"][0]["category_id"] = "fake"
    elif case == "incomplete":
        reply["items"].append(dict(reply["items"][0], item_id="item-2"))
    else:
        reply["search_needs"] *= 49
    with pytest.raises(InvalidExtraction):
        plan_from(reply)


@pytest.mark.parametrize("case", ["scope", "unconfirmed", "opposite"])
def test_clarification_blocks_search(reply, case):
    if case == "scope":
        reply.update(intent=None, search_needs=[])
    elif case == "unconfirmed":
        for label in reply["items"][0]["classifications"]:
            label["needs_confirmation"] = True
        reply.update(unresolved_mentions=["Sữa rửa mặt"], search_needs=[])
    else:
        reply["items"][0]["location"] = "checked"
    with pytest.raises(PlanningError):
        plan_from(reply)


def test_scope_and_target_are_derived_locally_for_each_leg(reply):
    row = reply["search_needs"][0]
    reply["search_needs"] += [dict(row, purpose=x) for x in ("transit", "import", "airline_policy")]
    plan, payload = plan_from(
        reply,
        trip={
            "segments": [
                {
                    "segment_id": "first",
                    "origin": {"country": "VN"},
                    "destination": {"country": "SG"},
                    "operating_carrier": "VJ",
                    "departure_date": "2026-12-20",
                },
                {
                    "segment_id": "next",
                    "origin": {"country": "SG"},
                    "destination": {"country": "JP"},
                    "marketing_carrier": "VJ",
                    "operating_carrier": "VN",
                    "departure_date": "2026-12-21",
                },
            ]
        },
    )
    facts = json.loads(payload["message"])
    assert facts["has_transfer"] and facts["check_import"]
    for field in ("segments", "VJ", "2026-12-20", "SG", "JP", "VN", "raw_text"):
        assert field not in payload["message"]
    assert len(plan.needs) == 6
    for need in plan.needs:
        first = need.segment_id == "first"
        local = need.purpose in {"transit", "import"}
        if local:
            assert not first
        for q in need.all_queries:
            assert q.country == ("JP" if need.purpose == "import" else "VN" if first else "SG")
            assert q.carrier == (None if local else "VJ" if first else "VN")
            assert q.flight_date.day == (20 if first else 21)
            if need.purpose == "airline_policy":
                assert q.doc_categories == ("airline_policy",)
            if local:
                assert "airline_policy" not in q.doc_categories


def test_whole_bag_keeps_allowance_and_each_piece_separate(reply):
    reply.update(
        intent="check_cabin_baggage",
        baggage={"pieces": [{"baggage_id": "bag-1", "item_ids": ["item-1"]}]},
    )
    reply["search_needs"].append(
        {"purpose": "allowance", "vi": "Hạn mức hành lý", "en": "Cabin allowance"}
    )
    with pytest.raises(InvalidExtraction):
        plan_from(reply)
    reply["search_needs"].append(
        {
            "purpose": "piece_limits",
            "baggage_id": "bag-1",
            "vi": "Kích thước kiện chính",
            "en": "Main cabin bag dimensions",
        }
    )
    plan, _ = plan_from(reply)
    assert [(n.item_id, n.baggage_id) for n in plan.needs] == [
        ("item-1", None),
        (None, None),
        (None, "bag-1"),
        ("item-1", None),
    ]
    assert all(q.doc_categories == ("airline_policy",) for n in plan.needs[1:] for q in n.queries)


def test_deduplicate_without_losing_item_links(reply):
    row = reply["search_needs"][0]
    reply["items"].append(dict(reply["items"][0], item_id="item-2"))
    reply["search_needs"] += [dict(row), dict(row, item_id="item-2", vi=VI.upper(), broader=EN)]
    plan, _ = plan_from(reply)
    assert len(plan.needs) == 4
    assert plan.needs[1].broader_query is None
    backend = Mock()
    backend.search.return_value = EMPTY
    result = execute_plan(plan, backend)
    assert backend.search.call_count == 4
    assert len(result.traces) == 8
    assert len(result.unscoped_policy_need_ids) == 2
    assert result.empty_need_ids == tuple(n.need_id for n in plan.needs)


@pytest.mark.parametrize(
    ("broaden", "hit_at", "count"),
    [(False, 0, 2), (True, 1, 2), (True, 2, 2), (True, 3, 3), (True, 0, 3)],
)
def test_broaden_only_for_empty_pairs_with_opt_in(reply, broaden, hit_at, count):
    plan, _ = plan_from(
        reply, trip={"segments": [{"segment_id": "leg", "operating_carrier": "VN"}]}
    )
    hit = Evidence(
        evidence_id="a",
        chunk_id="a",
        source_id="s",
        title="Test",
        publisher="Test",
        version="1",
        locator="p. 1",
        authority_tier=2,
        effective_status="active",
        verification_status="synthetic_test_fixture",
        excerpt="Example",
        baggage_scope="cabin",
    )
    backend = Mock()
    backend.search.side_effect = [
        SearchResponse(hits=(hit,), retrieval_mode="bm25_only") if i == hit_at else EMPTY
        for i in range(1, 4)
    ]
    result = execute_plan(plan, backend, broaden_empty=broaden)
    assert [call.args[0].query_text for call in backend.search.call_args_list] == [VI, EN, BROADER][
        :count
    ]
    assert len(result.traces) == count
    assert bool(result.empty_need_ids) == (not hit_at)
    if hit_at:
        assert result.evidence_for(plan.needs[0].need_id)[0].chunk_id == "a"


def test_broader_query_cannot_override_filters(reply):
    plan, _ = plan_from(reply)
    raw = plan.model_dump()
    raw["needs"][0]["broader_query"]["country"] = "JP"
    with pytest.raises(ValidationError, match="filters"):
        RetrievalPlan.model_validate(raw)


def test_model_error_does_not_retry():
    llm = Mock()
    llm.generate.side_effect = ModelError("503")
    writer = Mock()
    with pytest.raises(ModelError, match="503"):
        RetrievalPlanner().plan_turn(
            AgentInput(conversation_id="x", raw_text=TEXT),
            build_normalizer(CATALOG, model=llm),
            build_query_generator(model=writer),
        )
    llm.generate.assert_called_once()
    writer.generate.assert_not_called()


def response(output):
    text = json.dumps(output, ensure_ascii=False)
    return httpx.Response(
        200,
        json={"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": text}]}}]},
    )


def mock_gemini(monkeypatch, reply):
    monkeypatch.setenv("GEMINI_API_KEY", "offline-only")
    post = Mock(side_effect=[response(output) for output in split(reply)])
    monkeypatch.setattr(httpx, "post", post)
    return post


def run_cli(monkeypatch, name, *args):
    path = ROOT / "scripts/dev" / name
    monkeypatch.setattr(sys, "argv", [str(path), *args])
    runpy.run_path(str(path), run_name="__main__")


@pytest.mark.parametrize("mode", ["raw", "checked", "report", "cases"])
def test_distinct_models_and_skills_in_each_cli_mode(monkeypatch, capsys, tmp_path, reply, mode):
    post = mock_gemini(monkeypatch, reply)
    if mode == "report":
        run_cli(monkeypatch, "inspect_retrieval.py", "--text", TEXT)
    elif mode == "cases":
        path = tmp_path / "cases.json"
        path.write_text(
            json.dumps(
                {"cases": [{"id": "case-1", "text": TEXT, "names": ["untrusted-expected-label"]}]}
            )
        )
        run_cli(monkeypatch, "inspect_retrieval.py", "--cases", str(path))
    else:
        flags = ["--raw"] if mode == "raw" else []
        run_cli(monkeypatch, "inspect_input.py", "--with-queries", *flags, TEXT)
    out = capsys.readouterr().out
    assert post.call_count == 2
    reader, writer = post.call_args_list
    assert reader.args[0].endswith("/gemini-4-hydrogen:generateContent")
    assert writer.args[0].endswith("/gemini-3.5-flash-lite:generateContent")
    first, second = (call.kwargs["json"] for call in post.call_args_list)
    assert "untrusted-expected-label" not in str([first, second])
    assert "search_needs" not in str(first)
    for skill in ("classify-baggage-items", "normalize-baggage-units", "verify-baggage-input"):
        assert skill in str(first) and skill not in str(second)
    assert "plan-baggage-queries" in str(second) and "plan-baggage-queries" not in str(first)
    assert "raw_text" not in str(second) and "kéo" not in str(second["contents"])
    assert second["generationConfig"]["responseJsonSchema"]["required"] == ["search_needs"]
    if mode == "raw":
        a, b = split(reply)
        assert json.loads(out) == {"normalization": a, "queries": b}
    elif mode == "checked":
        assert RetrievalPlan.model_validate_json(out).needs[0].queries[0].query_text == VI
    else:
        assert VI in out and EN in out and BROADER in out


def test_cli_dry_run_and_standalone_normalization_are_separate(monkeypatch, capsys):
    for flags in [[], ["--with-queries"]]:
        run_cli(monkeypatch, "inspect_input.py", "--dry-run", "--raw", *flags, TEXT)
        body = json.loads(capsys.readouterr().out)
        if flags:
            assert body["queries"]["message"] is None
            assert "plan-baggage-queries" in body["queries"]["instructions"]
            assert body["queries"]["schema"]["required"] == ["search_needs"]
            assert body["normalization"]["model"] != body["queries"]["model"]
            body = body["normalization"]["body"]
        assert "plan-baggage-queries" not in str(body)
        assert "search_needs" not in str(body)


def test_cli_clarification_never_searches(monkeypatch, capsys, reply):
    reply.update(intent=None, search_needs=[], unresolved_mentions=["đưa lên máy bay"])
    del reply["items"][0]["liquid"]
    post = mock_gemini(monkeypatch, reply)
    run_cli(
        monkeypatch,
        "inspect_retrieval.py",
        "--text",
        "Sữa rửa mặt có được phép đưa lên máy bay không?",
    )
    post.assert_called_once()
    assert "xách tay hay ký gửi" in capsys.readouterr().out


def test_replay_raw_with_text_does_not_require_key_or_post(monkeypatch, capsys, tmp_path, reply):
    path = tmp_path / "response.json"
    path.write_text(json.dumps(reply), encoding="utf-8")
    run_cli(monkeypatch, "inspect_retrieval.py", "--replay", str(path), "--text", TEXT)
    out = capsys.readouterr().out
    assert f"VI · {VI}" in out and f"EN · {EN}" in out


def test_replay_fixture_and_invalid_arguments(monkeypatch, capsys):
    saved = ROOT / "tests/fixtures/retrieval/fish_sauce_queries.json"
    run_cli(monkeypatch, "inspect_retrieval.py", "--replay", str(saved))
    assert "fish sauce" in capsys.readouterr().out
    with pytest.raises(SystemExit) as error:
        run_cli(monkeypatch, "inspect_retrieval.py", "--replay", str(saved), "--cases", str(saved))
    assert error.value.code == 2


@pytest.mark.parametrize("invalid", ["query_in_input", "bad_category", "unresolved", "empty_items"])
def test_blocked_input_never_calls_query_model(monkeypatch, capsys, reply, invalid):
    post = mock_gemini(monkeypatch, reply)
    first, _ = split(reply)
    if invalid == "bad_category":
        first["items"][0]["classifications"][0]["category_id"] = "unknown"
    elif invalid == "query_in_input":
        first = reply
    elif invalid == "unresolved":
        first["unresolved_mentions"] = ["kéo"]
    else:
        first["items"] = []
    post.side_effect = [response(first)]
    if invalid in ("unresolved", "empty_items"):
        run_cli(monkeypatch, "inspect_retrieval.py", "--text", TEXT)
        assert "Cần làm rõ" in capsys.readouterr().out
    else:
        with pytest.raises(SystemExit) as error:
            run_cli(monkeypatch, "inspect_retrieval.py", "--text", TEXT)
        assert error.value.code == 1
    post.assert_called_once()


@pytest.mark.parametrize("status", [404, 503, 200])
def test_query_failure_does_not_retry_or_replace_input(monkeypatch, capsys, reply, status):
    post = mock_gemini(monkeypatch, reply)
    first, second = split(reply)
    second["intent"] = "check_checked_item"
    post.side_effect = [
        response(first),
        response(second) if status == 200 else httpx.Response(status),
    ]
    with pytest.raises(SystemExit) as error:
        run_cli(monkeypatch, "inspect_retrieval.py", "--text", TEXT)
    assert error.value.code == 1
    assert post.call_count == 2
    captured = capsys.readouterr()
    assert "model viết truy vấn" in captured.err
    assert VI not in captured.out
    if status == 404:
        assert "GEMINI_QUERY_MODEL" in captured.err and "GEMINI_INPUT_MODEL" not in captured.err


def test_raw_pair_replays_with_no_network_and_custom_models(monkeypatch, capsys, tmp_path, reply):
    post = mock_gemini(monkeypatch, reply)
    monkeypatch.setenv("GEMINI_INPUT_MODEL", "reader-1")
    monkeypatch.setenv("GEMINI_QUERY_MODEL", "writer-2")
    run_cli(monkeypatch, "inspect_input.py", "--with-queries", "--raw", TEXT)
    assert [c.args[0].split("/")[-1] for c in post.call_args_list] == [
        "reader-1:generateContent",
        "writer-2:generateContent",
    ]
    path = tmp_path / "both.json"
    path.write_text(capsys.readouterr().out)
    monkeypatch.delenv("GEMINI_API_KEY")
    run_cli(monkeypatch, "inspect_retrieval.py", "--replay", str(path), "--text", TEXT)
    assert VI in capsys.readouterr().out
    assert post.call_count == 2


def test_saved_normalization_only_calls_writer_after_validation(
    monkeypatch, capsys, tmp_path, reply
):
    post = mock_gemini(monkeypatch, reply)
    first, second = split(reply)
    post.side_effect = [response(second)]
    path = tmp_path / "reader.json"
    path.write_text(json.dumps(first))
    run_cli(monkeypatch, "inspect_retrieval.py", "--input-reply", str(path), "--text", TEXT)
    assert VI in capsys.readouterr().out
    assert post.call_args.args[0].endswith("/gemini-3.5-flash-lite:generateContent")
    with pytest.raises(SystemExit):
        run_cli(
            monkeypatch,
            "inspect_retrieval.py",
            "--input-reply",
            str(path),
            "--text",
            "Tôi mang kéo.",
        )
    post.assert_called_once()


def test_whole_bag_uses_normalized_pieces_and_keeps_personal_details_local(reply):
    reply.update(
        intent="check_cabin_baggage",
        baggage={
            "pieces": [{"baggage_id": "bag-a", "personal_item": False, "item_ids": ["item-1"]}]
        },
    )
    reply["items"][0]["location"] = "cabin"
    reply["search_needs"] += [
        {"purpose": "allowance", "vi": "Hạn mức xách tay", "en": "Carry-on allowance"},
        {
            "purpose": "piece_limits",
            "baggage_id": "bag-a",
            "vi": "Kích thước từng kiện",
            "en": "Cabin bag size limits",
        },
    ]
    _, payload = plan_from(reply, passenger={"passenger_type": "adult"})
    facts = json.loads(payload["message"])
    assert facts["baggage"]["pieces"] == [
        {"baggage_id": "bag-a", "personal_item": False, "item_ids": ["item-1"]}
    ]
    assert facts["items"][0]["location"] == "cabin"
    assert "adult" not in payload["message"] and "passenger" not in facts


POPCORN = "Bắp rang có được xách tay lên máy bay không?"


def test_popcorn_writer_rejects_complex_schema_and_first_reply_is_reusable(
    monkeypatch, capsys, tmp_path
):
    first = json.loads((ROOT / "tests/fixtures/retrieval/popcorn_input.json").read_bytes())
    second = {
        "search_needs": [
            {
                "purpose": "carriage",
                "item_id": "item-1",
                "vi": "Thực phẩm khô như bắp rang trong hành lý xách tay",
                "en": "Dry food and popcorn in cabin baggage",
            }
        ]
    }
    error = {
        "error": {
            "status": "INVALID_ARGUMENT",
            "message": "The specified schema produces a constraint with too many states. secret",
        }
    }
    post = mock_gemini(monkeypatch, {**first, **second})
    post.side_effect = [response(first), httpx.Response(400, json=error)]
    with pytest.raises(SystemExit) as failed:
        run_cli(monkeypatch, "inspect_input.py", "--with-queries", "--raw", POPCORN)
    assert failed.value.code == 1 and post.call_count == 2
    captured = capsys.readouterr()
    assert json.loads(captured.out) == first
    assert all(
        s in captured.err
        for s in (
            "HTTP 400",
            "gemini-3.5-flash-lite",
            "INVALID_ARGUMENT",
            "quá phức tạp",
            "--input-reply",
        )
    )
    assert "secret" not in captured.err and POPCORN not in captured.err
    body = post.call_args.kwargs["json"]
    schema = body["generationConfig"]["responseJsonSchema"]
    for keyword in ("maxItems", "minItems", "$defs", "$ref", "anyOf"):
        assert keyword not in str(schema)
    assert "dry_food" in str(body["contents"]) and POPCORN not in str(body["contents"])
    # Simulate the provider accepting the same request on a separate, explicit run.
    saved = tmp_path / "normalization.json"
    saved.write_text(captured.out, encoding="utf-8")
    post.reset_mock()
    post.side_effect = [response(second)]
    run_cli(monkeypatch, "inspect_retrieval.py", "--input-reply", str(saved), "--text", POPCORN)
    post.assert_called_once()
    assert post.call_args.kwargs["json"] == body
    assert "popcorn" in capsys.readouterr().out


@pytest.mark.parametrize("case", ["unresolved", "malformed", "service_error"])
def test_raw_keeps_only_validated_input_when_queries_unavailable(monkeypatch, capsys, reply, case):
    if case == "unresolved":
        reply["intent"] = None
    first, _ = split(reply)
    post = mock_gemini(monkeypatch, reply)
    errors = {
        "malformed": httpx.Response(
            200,
            json={
                "candidates": [
                    {"finishReason": "STOP", "content": {"parts": [{"text": "not valid JSON"}]}}
                ]
            },
        ),
        "service_error": httpx.Response(503),
    }
    post.side_effect = [response(first)] + ([errors[case]] if case in errors else [])
    with pytest.raises(SystemExit) as error:
        run_cli(monkeypatch, "inspect_input.py", "--with-queries", "--raw", TEXT)
    assert error.value.code == 1
    assert post.call_count == (1 if case == "unresolved" else 2)
    captured = capsys.readouterr()
    assert json.loads(captured.out) == first
    assert "--input-reply" in captured.err


def test_raw_first_failure_returns_no_untrusted_input(monkeypatch, capsys, reply):
    reply["items"][0]["raw_name"] = "fake item"
    post = mock_gemini(monkeypatch, reply)
    with pytest.raises(SystemExit):
        run_cli(monkeypatch, "inspect_input.py", "--with-queries", "--raw", TEXT)
    post.assert_called_once()
    assert not capsys.readouterr().out
