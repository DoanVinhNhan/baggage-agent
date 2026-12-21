import pytest
from pydantic import ValidationError

from flight_baggage_agent.domain.models.attribute import Length, Quantity, Weight
from flight_baggage_agent.domain.models.baggage import (
    BaggageCollection,
    BaggagePiece,
    Dimensions,
)


def test_total_is_never_distributed_or_mistaken_for_piece_weight():
    bags = BaggageCollection(
        declared_count=Quantity(state="provided", value=2),
        declared_weight_kg=Weight(state="provided", value=40),
        pieces=tuple(BaggagePiece(baggage_id=b, baggage_type="checked") for b in ("A", "B")),
    )
    assert all(b.weight_kg.value is None for b in bags.pieces)
    assert bags.declared_weight_kg.value == 40
    assert BaggageCollection.model_validate_json(bags.model_dump_json()) == bags


def test_linear_size_does_not_imply_dimensions():
    dims = Dimensions(linear_cm=Length(state="provided", value=210))
    assert dims.length_cm.value is dims.width_cm.value is dims.height_cm.value is None


def test_partial_inventory_allowed():
    count = Quantity(state="provided", value=2)
    piece = BaggagePiece(baggage_id="A")
    assert BaggageCollection(declared_count=count).pieces == ()
    assert BaggageCollection(declared_count=count, pieces=(piece,)).pieces_complete is None
    with pytest.raises(ValidationError, match="count"):
        BaggageCollection(declared_count=count, pieces=(piece,), pieces_complete=True)


def test_no_duplicate_piece_or_double_packing():
    piece = BaggagePiece(baggage_id="a", item_ids=("x",))
    with pytest.raises(ValidationError, match="duplicate baggage_id"):
        BaggageCollection(pieces=(piece, piece))
    with pytest.raises(ValidationError, match="duplicate item_id"):
        BaggageCollection(pieces=(piece, BaggagePiece(baggage_id="b", item_ids=("x",))))
    with pytest.raises(ValidationError, match="duplicate item_id"):
        BaggagePiece(baggage_id="a", item_ids=("x", "x"))


def test_personal_item_in_cabin():
    assert BaggagePiece(baggage_id="a", personal_item=True, baggage_type="cabin")
    with pytest.raises(ValidationError):
        BaggagePiece(baggage_id="b", personal_item=True, baggage_type="checked")
