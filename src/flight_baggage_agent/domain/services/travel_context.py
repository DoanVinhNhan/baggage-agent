"""Collect explicit context without auto-assigning a carrier to every leg."""

import re
from datetime import date
from itertools import pairwise

from ..models.input import AgentInput
from ..models.passenger import PassengerContext
from ..models.trip import FlightSegment, Place, RouteType, Trip
from .attribute_binder import flag
from .text import fold

_CARRIERS = {
    "vietnam airlines": "VN",
    "vna": "VN",
    "vietjet": "VJ",
    "vietjet air": "VJ",
}
_AIRLINE = re.compile(r"\b(?:vietnam airlines|vna|vietjet(?: air)?)\b")
_PLACES = {
    "ha noi": "VN",
    "da nang": "VN",
    "tp hcm": "VN",
    "ho chi minh": "VN",
    "viet nam": "VN",
    "tokyo": "JP",
    "osaka": "JP",
    "nhat": "JP",
    "nhat ban": "JP",
    "singapore": "SG",
    "han quoc": "KR",
    "seoul": "KR",
    "thai lan": "TH",
    "bangkok": "TH",
}
_PLACE = re.compile(
    r"\b(tu|di|den|qua canh(?: tai| o)?|noi chuyen(?: tai| o)?)\s+("
    + "|".join(sorted(_PLACES, key=len, reverse=True))
    + r")\b"
)


def travel_context(request: AgentInput, text: str) -> Trip | None:
    if request.trip is not None:
        return request.trip
    value = fold(text)
    airlines = list(_AIRLINE.finditer(value))
    marketing = operating = None
    for airline in airlines:
        before, after = value[: airline.start()], value[airline.end() :]
        if re.search(r"(?:mang ma|ban ve|ma ve)\s*$", before) or re.match(
            r"\s+ban ve", after
        ):
            marketing = _CARRIERS[airline[0]]
        if re.search(r"(?:khai thac boi|operated by)\s*$", before) or re.match(
            r"\s+khai thac", after
        ):
            operating = _CARRIERS[airline[0]]
    route = None
    if "noi dia" in value:
        route = RouteType.DOMESTIC
    if "quoc te" in value:
        route = RouteType.MIXED if route else RouteType.INTERNATIONAL

    origin = destination = None
    stops = []
    for place in _PLACE.finditer(value):
        location = Place(
            name=text[place.start(2) : place.end(2)], country=_PLACES[place[2]]
        )
        if place[1] == "tu":
            origin = location
        elif place[1] in {"den", "di"}:
            destination = location
        else:
            stops.append(location)

    cabin = re.search(r"\bhang (pho thong dac biet|pho thong|thuong gia)\b", value)
    flight = re.search(r"\b(vj|vn)\s?(\d{2,4})\b", value)
    day = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", value)
    departure = None
    if day:
        try:
            departure = date(int(day[3]), int(day[2]), int(day[1]))
        except ValueError:
            pass
    legs = []
    if any(
        (origin, destination, stops, marketing, operating, cabin, flight, departure)
    ):
        points = [origin, *stops, destination]
        for idx, (start, end) in enumerate(pairwise(points), 1):
            legs.append(
                FlightSegment(
                    segment_id=f"segment-{idx}",
                    origin=start,
                    destination=end,
                    marketing_carrier=marketing if not stops else None,
                    operating_carrier=operating if not stops else None,
                    flight_number=(flight[1] + flight[2]).upper()
                    if flight and not stops
                    else None,
                    cabin_class=text[cabin.start(1) : cabin.end(1)]
                    if cabin and not stops
                    else None,
                    departure_date=departure if idx == 1 else None,
                )
            )
    if not (route or airlines or legs):
        return None
    return Trip(
        route_type=route,
        segments=tuple(legs),
        mentioned_carrier=(
            text[airlines[0].start() : airlines[0].end()]
            if len(airlines) == 1
            else None
        ),
    )


def passenger_context(request: AgentInput, text: str) -> PassengerContext | None:
    if request.passenger is not None:
        return request.passenger
    infant = flag(
        text, "di cung tre so sinh|co tre so sinh di cung|mang theo tre so sinh"
    )
    return (
        PassengerContext(accompanied_infant=infant)
        if infant.value is not None
        else None
    )
