"""Offline boundary tests. Semantic evaluation lives in tests/integration/input."""

import json
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from pydantic import ValidationError

from flight_baggage_agent.application.orchestrators.input_normalizer import (
    Catalog,
    InputNormalizer,
)
from flight_baggage_agent.application.ports.language_model import (
    InvalidExtraction,
    ModelError,
)
from flight_baggage_agent.application.skills import INPUT_SKILLS
from flight_baggage_agent.domain.models.input import AgentInput, NormalizedInput
from flight_baggage_agent.domain.models.item import AlcoholByVolume
from flight_baggage_agent.infrastructure.llm.gemini import GeminiLanguageModel
from flight_baggage_agent.interfaces.cli.input_normalizer import build_normalizer

ROOT = Path(__file__).resolve().parents[3]
CATALOG = ROOT / "data/processed/ontology/ontology_v0.json"
TEXT = "  Vali xách tay có nước hoa 0,075 l, pin dự phòng đã bỏ ra rồi.  "


@pytest.fixture
def output():
    return {
        "intent": "check_cabin_baggage",
        "items": [
            {
                "item_id": "item-1",
                "raw_name": "nước hoa",
                "normalized_name": "nước hoa",
                "location": "cabin",
                "classifications": [
                    {
                        "category_id": "perfume_cosmetics",
                        "subtype_id": "perfume",
                        "confidence": 0.95,
                    },
                    {"category_id": "liquids_gels_creams", "confidence": 0.9},
                ],
                "liquid": {"container_volume_ml": {"value": 75, "raw_value": "0,075 l"}},
            }
        ],
        "baggage": {"pieces": [{"baggage_id": "bag-1", "item_ids": ["item-1"]}]},
        "unresolved_mentions": [],
    }


def normalize(data, text=TEXT, **context):
    llm = Mock()
    llm.generate.return_value = json.dumps(data, ensure_ascii=False)
    normalizer = InputNormalizer(llm, Catalog.model_validate_json(CATALOG.read_bytes()))
    result = normalizer.normalize(AgentInput(conversation_id="session", raw_text=text, **context))
    llm.generate.assert_called_once()
    return result


def test_no_tools_or_second_call_and_private_context_stays_local(monkeypatch, output):
    monkeypatch.setenv("GEMINI_API_KEY", "offline-test")
    monkeypatch.setenv("GEMINI_INPUT_MODEL", "test-model")
    text = json.dumps(output, ensure_ascii=False)
    parts = [{"thought": True, "text": "ignore"}, {"text": text[:20]}, {"text": text[20:]}]
    post = Mock(
        return_value=httpx.Response(
            200, json={"candidates": [{"finishReason": "STOP", "content": {"parts": parts}}]}
        )
    )
    monkeypatch.setattr(httpx, "post", post)
    service = build_normalizer(CATALOG)
    request = AgentInput(
        conversation_id="private-id",
        raw_text=TEXT,
        trip={"mentioned_carrier": "private-carrier"},
        passenger={"passenger_type": "adult"},
        intent_hint="check_cabin_baggage",
    )
    result = service.normalize(request)
    post.assert_called_once()
    url = post.call_args.args[0]
    kwargs = post.call_args.kwargs
    assert url.endswith("/models/test-model:generateContent")
    assert "offline-test" not in url
    assert kwargs["headers"]["x-goog-api-key"] == "offline-test"
    assert kwargs["timeout"].connect == 15 and kwargs["timeout"].read == 120
    assert kwargs["follow_redirects"] is False
    payload = kwargs["json"]
    assert set(payload) == {"systemInstruction", "contents", "generationConfig"}
    assert "private-id" not in str(payload) and "private-carrier" not in str(payload)
    prompt = payload["systemInstruction"]["parts"][0]["text"]
    for name in INPUT_SKILLS:
        path = ROOT / "src/flight_baggage_agent/application/skills" / name / "SKILL.md"
        assert path.read_text(encoding="utf-8") in prompt
    assert "perfume_cosmetics" in prompt and TEXT not in prompt
    assert json.loads(payload["contents"][0]["parts"][0]["text"]) == {
        "raw_text": TEXT,
        "locale": "vi-VN",
        "intent_hint": "check_cabin_baggage",
    }
    schema = payload["generationConfig"]["responseJsonSchema"]
    assert "original_input" not in schema["properties"]
    assert set(schema["$defs"]["Weight"]["properties"]) == {"raw_value", "value"}
    assert "method" not in schema["$defs"]["ItemClassification"]["properties"]
    assert result.original_input == request
    assert result.trip == request.trip and result.passenger == request.passenger
    (item,) = result.items
    assert item.classifications[0].method == "llm"
    assert item.classifications[0].source == "ontology-0.1.0"
    assert result.baggage.pieces[0].item_ids == (item.item_id,)
    size = item.liquid.container_volume_ml
    assert (size.value, size.unit, size.raw_value) == (75, "ml", "0,075 l")
    assert size.source == "user" and size.method == "llm" and not size.confirmed
    assert NormalizedInput.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize(
    "bad",
    [
        {"original_input": {}},
        {"decision": "allowed"},
        {"items": None},
        {"intent": "unrecognized"},
        {"unresolved_mentions": ["invented"]},
        {"baggage": {"pieces": [{"baggage_id": "a", "item_ids": ["missing"]}]}},
        {"baggage": {"pieces": [{"baggage_id": "a", "baggage_type": "checked"}]}},
    ],
)
def test_bad_response_is_rejected(output, bad):
    with pytest.raises(InvalidExtraction):
        normalize({**output, **bad})


@pytest.mark.parametrize(
    "bad",
    [
        {"raw_name": "nước mắm"},
        {"classifications": []},
        {"classifications": [{"category_id": "no-such-id", "confidence": 0.9}]},
        {
            "classifications": [
                {"category_id": "perfume_cosmetics", "subtype_id": "camera", "confidence": 0.9}
            ]
        },
        {
            "classifications": [
                {"category_id": "perfume_cosmetics", "confidence": 0.9, "needs_confirmation": True}
            ]
        },
        {"weight_kg": {"value": 7, "raw_value": "7 kg"}},
        {"weight_kg": {"value": 7}},
        {"weight_kg": {"state": "provided", "confirmed": True}},
        {"quantity": {"value": 0, "raw_value": "0"}},
        {"liquid": {"container_volume_ml": {"value": -75, "raw_value": "0,075 l"}}},
    ],
)
def test_invalid_data_and_forged_provenance(output, bad):
    output["items"][0].update(bad)
    with pytest.raises(InvalidExtraction):
        normalize(output)


def test_conflict_and_unknown_without_guessing(output):
    with pytest.raises(InvalidExtraction):
        normalize(output, intent_hint="check_checked_item")
    result = normalize(
        {
            "items": [{"item_id": "i", "raw_name": "X-88"}],
            "intent": None,
            "unresolved_mentions": ["X-88"],
        },
        "X-88",
    )
    assert result.intent is None
    assert not result.items[0].classifications


def test_abv_range():
    with pytest.raises(ValidationError):
        AlcoholByVolume(state="provided", value=101)


@pytest.mark.parametrize("answer", ["bad JSON", "null", "[]", "{}", '{"items":[]}'])
def test_no_parser_fallback(answer):
    llm = Mock()
    llm.generate.return_value = answer
    normalizer = InputNormalizer(llm, Catalog.model_validate_json(CATALOG.read_bytes()))
    with pytest.raises(InvalidExtraction):
        normalizer.normalize(AgentInput(conversation_id="c", raw_text=TEXT))
    llm.generate.assert_called_once()


def test_key_required(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ModelError, match="GEMINI_API_KEY"):
        build_normalizer(CATALOG)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(429, text="private-id"),
        httpx.Response(200, text="private-id"),
        httpx.Response(200, json={"candidates": []}),
        httpx.Response(200, json={"candidates": [{"finishReason": "MAX_TOKENS"}]}),
        httpx.Response(
            200, json={"candidates": [{"finishReason": "STOP", "content": {"parts": []}}]}
        ),
        httpx.ReadTimeout("private-id"),
    ],
)
def test_transport_errors_are_sanitized(monkeypatch, response):
    post = Mock(side_effect=[response])
    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(ModelError) as exc:
        GeminiLanguageModel(api_key="private-id").generate(
            instructions="test", message="private-id", schema={}
        )
    assert "private-id" not in str(exc.value)
    post.assert_called_once()


def test_all_32_prompts_use_real_text_without_labels():
    cases = json.loads((ROOT / "data/eval/domain/input-normalization-v1.json").read_text())["cases"]
    assert len(cases) == 32
    llm = Mock()
    service = InputNormalizer(llm, Catalog.model_validate_json(CATALOG.read_bytes()))
    for case in cases:
        # An abstention stub tests routing only. Expected labels never drive the model.
        llm.generate.return_value = json.dumps(
            {"intent": None, "items": [], "unresolved_mentions": [case["text"]]}
        )
        data = service.normalize(AgentInput(conversation_id=case["id"], raw_text=case["text"]))
        assert data.intent is None and not data.items
        assert json.loads(llm.generate.call_args.kwargs["message"]) == {
            "locale": "vi-VN",
            "raw_text": case["text"],
        }
    assert llm.generate.call_count == 32


@pytest.mark.parametrize("raw", [False, True])
def test_cli_prints_one_result(monkeypatch, capsys, output, raw):
    import runpy
    import sys

    monkeypatch.setenv("GEMINI_API_KEY", "offline-test")
    answer = json.dumps(output, ensure_ascii=False)
    generate = Mock(return_value=answer)
    monkeypatch.setattr(GeminiLanguageModel, "generate", generate)
    script = ROOT / "scripts/dev/inspect_input.py"
    flags = ["--raw"] if raw else []
    monkeypatch.setattr(sys, "argv", [str(script), *flags, TEXT])
    runpy.run_path(str(script), run_name="__main__")
    generate.assert_called_once()
    printed = capsys.readouterr().out
    if raw:
        assert printed == answer + "\n"
    else:
        parsed = NormalizedInput.model_validate_json(printed)
        assert parsed.original_input.raw_text == TEXT
        assert parsed.items[0].liquid.container_volume_ml.value == 75
