"""Offline model-3 tests. Document and model examples are invented fixtures."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from flight_baggage_agent.application.orchestrators.answer_generator import AnswerGenerator
from flight_baggage_agent.application.orchestrators.retrieval_executor import execute_plan
from flight_baggage_agent.application.ports.language_model import InvalidExtraction, ModelError
from flight_baggage_agent.application.ports.retriever import SearchResponse
from flight_baggage_agent.application.queries.answer_context import build_answer_context
from flight_baggage_agent.domain.models.evidence import Evidence
from flight_baggage_agent.domain.models.input import NormalizedInput
from flight_baggage_agent.domain.models.retrieval import EvidenceNeed, RetrievalPlan, SearchQuery
from flight_baggage_agent.interfaces.cli.answer import render_answer

ROOT = Path(__file__).resolve().parents[3]
QUOTE = "Hộp mẫu X được mang theo."
QUOTE2 = "Chỉ chấp nhận hộp có lớp bọc."
EXPLANATION = "Bạn được mang hộp mẫu X trong hành lý xách tay."


def source(key="a", excerpt=QUOTE, **fields):
    return Evidence.model_validate(
        dict(
            {
                "evidence_id": key,
                "chunk_id": key,
                "source_id": f"doc-{key}",
                "title": "Tài liệu thử nghiệm",
                "publisher": "Hãng thử",
                "version": "v3",
                "locator": "Trang 16",
                "url": "https://example.org/policy",
                "baggage_scope": "both",
                "authority_tier": 2,
                "verification_status": "verified",
                "effective_status": "active",
                "public_for_llm": True,
                "excerpt": excerpt,
            },
            **fields,
        )
    )


def setup_result(*sources, intent="check_cabin_item", operator="ZZ", more=(), baggage=None):
    context = NormalizedInput.model_validate(
        {
            "original_input": {"raw_text": "private-text", "conversation_id": "private-id"},
            "intent": intent,
            "baggage": baggage,
            "items": [
                {
                    "item_id": "x",
                    "normalized_name": "hộp mẫu X",
                    "raw_name": "private-item",
                    "classifications": [
                        {"category_id": "test", "method": "test", "confidence": 1, "source": "test"}
                    ],
                }
            ],
            "trip": {
                "segments": [
                    {
                        "segment_id": "leg",
                        "operating_carrier": operator,
                        "marketing_carrier": "YY",
                        "flight_number": "secret-number",
                        "departure_date": "2026-12-28",
                        "origin": {"country": "VN", "airport": "HAN", "name": "private-address"},
                        "destination": {"country": "VN", "airport": "SGN"},
                    }
                ]
            },
            "passenger": {
                "passenger_type": "adult",
                "medical_requirements": {"state": "provided", "value": "private-patient"},
            },
        }
    )
    needs = []
    for ix, (purpose, target) in enumerate([("airline_policy", {"item_id": "x"}), *more], 1):
        query = SearchQuery(
            query_id=f"q{ix}",
            query_text=f"private-query-{ix}",
            carrier=operator,
            baggage_type=context.intent.baggage_type,
            doc_categories=("airline_policy",),
        )
        needs.append(
            EvidenceNeed(
                need_id=f"n{ix}", purpose=purpose, segment_id="leg", queries=(query,), **target
            )
        )
    backend = Mock()
    backend.search.return_value = SearchResponse(hits=sources, retrieval_mode="hybrid")
    return execute_plan(RetrievalPlan(normalized_input=context, needs=needs), backend)


def row(**fields):
    return dict(
        {
            "need_id": "n1",
            "ref": "C1",
            "quote": QUOTE,
            "explanation": EXPLANATION,
            "status": "allowed",
            "check": "general",
        },
        **fields,
    )


def generate(result, *rows, **fields):
    llm = Mock()
    llm.generate.return_value = json.dumps(
        dict(
            {"findings": rows, "question": "", "question_need_id": "", "missing_field": ""},
            **fields,
        ),
        ensure_ascii=False,
    )
    answer = AnswerGenerator(llm).answer(result)
    llm.generate.assert_called_once()
    return answer, llm.generate.call_args.kwargs


@pytest.mark.parametrize("intent", ["check_cabin_item", "check_checked_item"])
def test_separate_prompt_and_real_source_mapping(intent):
    text = "Tiêu đề\n" + "r" * 220 + "\n" + QUOTE + "\nDòng cuối."
    result = setup_result(source(excerpt=text), intent=intent)
    answer, request = generate(result, row(explanation="Hộp mẫu X phù hợp với cách mang này."))
    skill = ROOT / "src/flight_baggage_agent/application/skills/answer-baggage-question/SKILL.md"
    assert request["instructions"] == skill.read_text()
    assert "plan-baggage-queries" not in request["instructions"]
    assert "classify-baggage-items" not in request["instructions"]
    assert "search_needs" not in str(request["schema"])
    assert "$ref" not in str(request["schema"]) and "maxItems" not in str(request["schema"])
    message = json.loads(request["message"])
    assert message["chunks"]["C1"]["text"] == text
    assert message["facts"]["segments"][0]["operating_carrier"] == "ZZ"
    assert message["facts"]["baggage_type"] == result.plan.normalized_input.intent.baggage_type
    assert message["needs"][0]["decisive_refs"] == ["C1"]
    assert "private-" not in request["message"] and "secret-number" not in request["message"]
    assert "example.org" not in request["message"]
    assert answer.output.processing_status == "completed"
    assert answer.output.item_results[0].item_id == "x"
    assert answer.output.overall_decision.evidence_ids == ("a",)
    rendered = render_answer(answer)
    assert "Trang 16" in rendered and "v3" in rendered and "https://example.org/policy" in rendered
    assert "HAN → SGN" in rendered and "private-" not in rendered
    assert ("ký gửi" if "checked" in intent else "xách tay") in rendered


@pytest.mark.parametrize(
    "fields",
    [
        {"public_for_llm": False},
        {"verification_status": "synthetic_test_fixture"},
        {"authority_tier": 5},
        {"effective_status": "suspended"},
        {"effective_status": "expired"},
        {"effective_from": "2027-01-01"},
        {"effective_to": "2026-11-02"},
        {"countries": ["US"]},
        {"airports": ["JFK"]},
        {"carriers": ["YY"]},
        {"route_types": ["international"]},
    ],
)
def test_no_usable_chunks_never_call_llm(fields):
    llm = Mock()
    result = setup_result(source(**fields))
    for inputs in [result, setup_result()]:
        a = AnswerGenerator(llm).answer(inputs)
        assert a.output.overall_decision.status == "manual_review"
        assert not a.output.evidence
    llm.generate.assert_not_called()


def test_no_cross_bag_leak_even_if_a_retriever_is_bypassed():
    result = setup_result(source())
    result = result.model_copy(update={"evidence": (source(baggage_scope="checked"),)})
    assert not build_answer_context(result).sources


@pytest.mark.parametrize(
    "fields",
    [
        {"ref": "C8"},
        {"need_id": "made-up"},
        {"quote": "Nội dung tự tạo."},
        {"quote": "X"},
        {"explanation": "Xem https://bad.example/"},
        {"explanation": "Tự trích dẫn [75]."},
        {"check": "weight"},
    ],
)
def test_invalid_citations_do_not_reach_the_passenger(fields):
    answer, _ = generate(setup_result(source()), row(**fields))
    assert answer.output.processing_status == "needs_review" and not answer.citations
    assert EXPLANATION not in render_answer(answer)


def test_reference_cannot_be_transferred_to_different_need():
    result = setup_result(source(), source("b", QUOTE2), more=[("packaging", {"item_id": "x"})])
    traces = [
        t.model_copy(update={"evidence_ids": (key,)})
        for t, key in zip(result.traces, "ab", strict=True)
    ]
    result = result.model_copy(update={"traces": tuple(traces)})
    answer, _ = generate(result, row(need_id="n2"))
    assert not answer.citations


@pytest.mark.parametrize(
    "fields",
    [
        {"verification_status": "preliminary"},
        {"verification_status": "unverified"},
        {"review_overdue": True},
    ],
)
def test_weak_sources_can_explain_but_not_decide(fields):
    result = setup_result(source(**fields))
    answer, _ = generate(result, row())
    assert EXPLANATION not in render_answer(answer)
    info = "Tài liệu thử nghiệm đề cập đến hộp mẫu X."
    answer, _ = generate(result, row(status="reference", explanation=info))
    assert answer.output.processing_status == "needs_review"
    assert info in render_answer(answer) and "xác minh" in render_answer(answer)


def test_unknown_operator_and_single_incremental_question():
    result = setup_result(source(carriers=["ZZ"]), operator=None)
    answer, _ = generate(result, row())
    assert EXPLANATION not in render_answer(answer)
    question = "Hãng nào khai thác chuyến bay của bạn?"
    answer, _ = generate(
        result, question=question, question_need_id="n1", missing_field="operating_carrier"
    )
    assert answer.output.processing_status == "needs_information"
    assert answer.output.next_question.item_id == "x"
    assert answer.output.next_question.segment_id == "leg"
    assert question in render_answer(answer)
    for bad in ["Hãng nào? Ngày nào?", "Xem https://bad.example?", ""]:
        answer, _ = generate(
            result, question=bad, question_need_id="n1", missing_field="operating_carrier"
        )
        assert not answer.output.next_question


def test_conflicting_sources_must_be_distinct():
    one = row(status="conflict", explanation="Nguồn thứ nhất có nội dung khác.")
    two = row(
        status="conflict", ref="C2", quote=QUOTE2, explanation="Nguồn thứ hai yêu cầu bọc hộp."
    )
    result = setup_result(source(), source("b", QUOTE2))
    a, _ = generate(result, one, two)
    assert a.output.processing_status == "needs_review"
    assert a.output.conflicts[0].evidence_ids == ("a", "b")
    bad, _ = generate(result, one, one)
    assert not bad.citations


def test_deduplication_and_incomplete_coverage():
    result = setup_result(source(), more=[("volume", {"item_id": "x"})])
    a, payload = generate(result, row())
    assert len(json.loads(payload["message"])["chunks"]) == 1
    assert a.output.processing_status == "needs_review"
    b, _ = generate(result, row(), row(need_id="n2"))
    assert b.output.processing_status == "completed"
    assert len(b.output.evidence) == 1 and render_answer(b).count(EXPLANATION) == 1


def test_truncation_never_confirms_the_whole_request(monkeypatch):
    monkeypatch.setattr("flight_baggage_agent.application.queries.answer_context.MAX_CHUNKS", 1)
    answer, _ = generate(setup_result(source(), source("b", QUOTE2)), row())
    assert answer.truncated and answer.output.processing_status == "needs_review"


@pytest.mark.parametrize("intent", ["check_checked_baggage", "check_cabin_baggage"])
def test_complete_baggage_requires_piece_checks_and_full_inventory(intent):
    bag = {
        "pieces_complete": True,
        "pieces": [
            {
                "baggage_id": "one",
                "contents_complete": True,
                "item_ids": ["x"],
                "weight_kg": {"state": "provided", "value": 2},
                "dimensions": {"linear_cm": {"state": "provided", "value": 40}},
            }
        ],
    }
    more = [("allowance", {}), ("piece_limits", {"baggage_id": "one"})]
    rows = [
        row(),
        row(need_id="n2"),
        row(need_id="n3", check="weight"),
        row(need_id="n3", check="dimensions"),
    ]
    result = setup_result(source(), intent=intent, more=more, baggage=bag)
    good, _ = generate(result, *rows)
    assert good.output.processing_status == "completed"
    assert len(good.output.baggage_results[0].checks) == 4
    missing, _ = generate(result, *rows[:-1])
    assert missing.output.processing_status == "needs_review"
    bag["pieces"][0]["contents_complete"] = False
    partial, _ = generate(setup_result(source(), intent=intent, more=more, baggage=bag), *rows)
    assert partial.output.processing_status == "needs_review"


def test_conditions_and_no_relevant_evidence():
    result = setup_result(source(excerpt=QUOTE2))
    a, _ = generate(
        result, row(quote=QUOTE2, status="conditional", explanation="Bạn cần bọc hộp mẫu.")
    )
    assert a.output.overall_decision.conditions[0].evidence_ids == ("a",)
    b, _ = generate(result)
    assert b.output.processing_status == "needs_review"
    assert not b.output.evidence


def test_invalid_generation_and_provider_errors_are_not_retried():
    model = Mock()
    model.generate.side_effect = [ModelError("HTTP 503"), "not valid json", '{"findings":[]}']
    service = AnswerGenerator(model)
    result = setup_result(source())
    with pytest.raises(ModelError, match="model trả lời.*503"):
        service.answer(result)
    for _ in range(2):
        with pytest.raises(InvalidExtraction):
            service.answer(result)
    assert model.generate.call_count == 3


def test_implicit_contradiction_does_not_silently_become_a_prohibition():
    answer, _ = generate(
        setup_result(source(), source("b", "Không nhận hộp X.")),
        row(),
        row(
            status="prohibited",
            ref="C2",
            quote="Không nhận hộp X.",
            explanation="Không nhận hộp X.",
        ),
    )
    assert answer.output.processing_status == "needs_review"
    assert answer.output.conflicts[0].evidence_ids == ("a", "b")


def test_distinct_sources_and_one_missing_target_do_not_complete():
    result = setup_result(source())
    item = result.plan.normalized_input.items[0]
    context = result.plan.normalized_input.model_copy(
        update={"items": (item, item.model_copy(update={"item_id": "unplanned"}))}
    )
    result = result.model_copy(
        update={"plan": result.plan.model_copy(update={"normalized_input": context})}
    )
    answer, _ = generate(result, row())
    assert answer.output.processing_status == "needs_review"


def test_distinct_verified_prohibition_and_approval():
    for status in ("prohibited", "airline_approval_required"):
        result = setup_result(source(excerpt="Điều khoản thử nghiệm."))
        answer, _ = generate(
            result,
            row(
                status=status, quote="Điều khoản thử nghiệm.", explanation="Điều khoản thử nghiệm."
            ),
        )
        assert answer.output.overall_decision.status == status
