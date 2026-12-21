import pytest
from pydantic import ValidationError

from flight_baggage_agent.domain.models.evidence import Evidence

SOURCE = dict(
    evidence_id="e1",
    source_id="fixture-1",
    chunk_id="chunk-01",
    excerpt="Ví dụ",
    title="Test only",
    publisher="Fixture",
    version="v1",
    locator="Trang 2",
    effective_status="active",
    verification_status="synthetic_test_fixture",
    authority_tier=2,
    baggage_scope="both",
)


def test_evidence_keeps_locator_and_distinguishes_effective_and_verified():
    e = Evidence(**SOURCE, url="https://example.org/policy", effective_from="2026-01-01")
    assert e.verification_status == "synthetic_test_fixture"
    assert e.locator == "Trang 2" and e.effective_status == "active"
    assert Evidence.model_validate_json(e.model_dump_json()) == e


@pytest.mark.parametrize(
    "change",
    [
        {"source_id": " "},
        {"locator": ""},
        {"chunk_id": ""},
        {"excerpt": "  "},
        {"verification_status": "probably"},
        {"authority_tier": 0},
        {"authority_tier": 6},
        {"url": "file:///tmp/fake"},
        {"effective_status": "maybe"},
        {"effective_from": "2026-04-02", "effective_to": "2026-04-01"},
    ],
)
def test_invalid_evidence(change):
    with pytest.raises(ValidationError):
        Evidence(**(SOURCE | change))
