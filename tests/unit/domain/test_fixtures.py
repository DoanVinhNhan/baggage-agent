"""Exercise independent inputs together without using a retrieval backend."""

import ast
import sys
from pathlib import Path

import flight_baggage_agent.domain as domain
from flight_baggage_agent.domain.decisions.result import AgentOutput
from flight_baggage_agent.domain.models.baggage import BaggageCollection
from flight_baggage_agent.domain.models.conversation import ConversationState
from flight_baggage_agent.domain.models.input import AgentInput, NormalizedInput
from flight_baggage_agent.domain.models.item import Item
from flight_baggage_agent.domain.models.retrieval import RetrievalPlan
from flight_baggage_agent.domain.models.trip import Trip
from flight_baggage_agent.domain.rules.model import Rule

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "domain"


def test_components_fit_together_without_assuming_missing_values():
    item = Item.model_validate_json((FIXTURES / "items/power-bank.json").read_bytes())
    bags = BaggageCollection.model_validate_json(
        (FIXTURES / "baggage/two-pieces.json").read_bytes()
    )
    trip = Trip.model_validate_json((FIXTURES / "trips/connecting-flight.json").read_bytes())
    turn = AgentInput(conversation_id="demo", raw_text="Hai vali ký gửi tổng 40 kg", trip=trip)
    normalized = NormalizedInput(
        original_input=turn, intent="check_checked_baggage", items=(item,), baggage=bags
    )
    assert normalized.segment_ids == {"outbound", "connection"}
    assert bags.pieces[0].item_ids == (item.item_id,)
    assert bags.pieces[0].weight_kg.value is None and item.battery.capacity_wh.value is None
    assert NormalizedInput.model_validate_json(normalized.model_dump_json()) == normalized


def test_domain_has_no_adapter_imports():
    # Keep the dependency rule executable even when tests also load the knowledge stack.
    root = Path(domain.__file__).parent
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    assert node.level <= len(path.relative_to(root).parts), path
                    continue
                names = [node.module]
            else:
                continue
            for name in names:
                assert (
                    name.split(".")[0] in sys.stdlib_module_names
                    or name.split(".")[0] == "pydantic"
                    or name.startswith("flight_baggage_agent.domain.")
                ), (path, name)


def test_internal_models_expose_serializable_schemas():
    for model in (AgentInput, NormalizedInput, ConversationState, Rule, RetrievalPlan, AgentOutput):
        assert model.model_json_schema()["title"] == model.__name__
