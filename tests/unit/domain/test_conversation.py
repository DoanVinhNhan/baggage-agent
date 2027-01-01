import pytest
from pydantic import ValidationError

from flight_baggage_agent.domain.decisions.follow_up import FollowUpQuestion
from flight_baggage_agent.domain.models.conversation import ConversationState
from flight_baggage_agent.domain.models.input import NormalizedInput

TURN = {
    "original_input": {
        "conversation_id": "s",
        "raw_text": "Hai sạc dự phòng",
        "trip": {"segments": [{"segment_id": "leg-1"}]},
    },
    "items": [{"item_id": key, "raw_name": "sạc dự phòng"} for key in ("p1", "p2")],
    "baggage": {"pieces": [{"baggage_id": "b", "item_ids": ["p1", "p2"]}]},
}


def question(**target):
    return FollowUpQuestion(
        question_id="q",
        attribute_name="battery.capacity_wh",
        question="Pin thứ hai ghi bao nhiêu Wh?",
        reason="Cần thông số",
        **target,
    )


def test_second_item_can_be_addressed_after_round_trip():
    state = ConversationState(
        normalized_input=NormalizedInput.model_validate(TURN),
        pending_question=question(item_id="p2", segment_id="leg-1"),
        previous_decisions=({"revision": 1, "status": "insufficient_information"},),
        revision=2,
    )
    restored = ConversationState.model_validate_json(state.model_dump_json())
    assert restored == state and restored.conversation_id == "s"
    assert restored.pending_question.item_id == restored.normalized_input.items[1].item_id
    assert ConversationState(normalized_input=TURN, pending_question=question(baggage_id="b"))


@pytest.mark.parametrize(
    "target",
    [
        {"item_id": "p3"},
        {"baggage_id": "missing"},
        {"segment_id": "leg-2"},
        {"item_id": "p1", "baggage_id": "b"},
        {"priority": -1},
    ],
)
def test_invalid_question_target(target):
    with pytest.raises(ValidationError):
        ConversationState(normalized_input=TURN, pending_question=question(**target))


def test_future_decision_rejected():
    with pytest.raises(ValidationError, match="revision"):
        ConversationState(
            normalized_input=TURN, previous_decisions=({"revision": 2, "status": "manual_review"},)
        )
