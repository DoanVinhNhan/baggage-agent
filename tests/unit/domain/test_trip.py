import pytest
from pydantic import ValidationError

from flight_baggage_agent.domain.models.passenger import PassengerContext
from flight_baggage_agent.domain.models.trip import FlightSegment, Trip


def test_ordered_three_leg_mixed_trip_and_codeshare():
    trip = Trip(
        route_type="mixed",
        segments=(
            FlightSegment(
                segment_id="a",
                origin={"airport": "DAD"},
                destination={"airport": "HAN"},
                marketing_carrier="VN",
                operating_carrier="VJ",
            ),
            FlightSegment(
                segment_id="b", origin={"airport": "HAN"}, destination={"airport": "SIN"}
            ),
            FlightSegment(segment_id="c", origin={"airport": "SIN"}, destination={"country": "JP"}),
        ),
    )
    assert [s.segment_id for s in trip.segments] == ["a", "b", "c"]
    assert trip.segments[0].marketing_carrier != trip.segments[0].operating_carrier
    assert trip.segments[1].operating_carrier is None
    assert Trip.model_validate_json(trip.model_dump_json()) == trip


def test_partial_trip_and_passenger_context():
    trip = Trip(mentioned_carrier="Vietjet", segments=(FlightSegment(segment_id="a"),))
    assert trip.segments[0].operating_carrier is None
    assert PassengerContext().accompanied_infant.value is None
    with pytest.raises(ValidationError):
        PassengerContext(passport_number="invalid")


@pytest.mark.parametrize(
    "data",
    [
        {"operating_carrier": "Vietjet"},
        {"origin": {"country": "VNM"}},
        {"destination": {"airport": "JP"}},
        {"departure_date": "2026-02-30"},
    ],
)
def test_invalid_segment_data(data):
    with pytest.raises(ValidationError):
        FlightSegment(segment_id="x", **data)


def test_duplicate_segments():
    leg = FlightSegment(segment_id="a")
    with pytest.raises(ValidationError, match="segment_id"):
        Trip(segments=(leg, leg))
