from decimal import Decimal

import pytest
from pydantic import ValidationError

from flight_baggage_agent.domain.rules.model import Rule

RULE = dict(
    rule_id="fixture",
    version="0.1.0",
    scope={"baggage_type": "checked"},
    evidence_ids=["fixture-e1"],
    decision="conditional",
)
EXISTS = {"operator": "exists", "attribute": "test.flag"}


@pytest.mark.parametrize("op", ["gt", "gte", "lt", "lte"])
def test_decimal_comparisons(op):
    rule = Rule(
        **RULE, condition=dict(operator=op, attribute="test.value", value="3.002", unit="ml")
    )
    assert rule.condition.value == Decimal("3.002")
    assert Rule.model_validate_json(rule.model_dump_json()) == rule


def test_nested_all_any_and_exception():
    rule = Rule(
        **RULE,
        condition={
            "operator": "all",
            "conditions": [
                EXISTS,
                {
                    "operator": "any",
                    "conditions": [
                        {"operator": "eq", "attribute": "test.flag", "value": False},
                        {"operator": "in", "attribute": "test.kind", "values": ["a", "b"]},
                    ],
                },
            ],
        },
        exceptions=({"operator": "neq", "attribute": "test.kind", "value": "x"},),
        required_attributes=("test.flag",),
    )
    restored = Rule.model_validate_json(rule.model_dump_json())
    assert restored == rule and restored.condition.conditions[1].conditions[0].value is False


@pytest.mark.parametrize(
    "condition",
    [
        {"operator": "all", "conditions": []},
        {"operator": "any", "conditions": [None]},
        {"operator": "gt", "attribute": "a", "value": "unknown"},
        {"operator": "lt", "attribute": "a", "value": "Infinity"},
        {"operator": "eq", "attribute": "a"},
        {"operator": "in", "attribute": "a", "values": []},
        {"operator": "exists", "attribute": "a", "value": 5},
        {"operator": "eval", "code": "x"},
    ],
)
def test_invalid_condition_shapes(condition):
    with pytest.raises(ValidationError):
        Rule(**RULE, condition=condition)


@pytest.mark.parametrize(
    "data",
    [
        {"subtype_id": "orphan"},
        {"evidence_ids": []},
        {"evidence_ids": ["a", "a"]},
        {"required_attributes": ["a", "a"]},
        {"scope": {"baggage_type": "both"}},
        {
            "scope": {
                "baggage_type": "cabin",
                "effective_from": "2026-02-01",
                "effective_to": "2026-01-01",
            }
        },
    ],
)
def test_invalid_rule(data):
    with pytest.raises(ValidationError):
        Rule(**(RULE | data), condition=EXISTS)
