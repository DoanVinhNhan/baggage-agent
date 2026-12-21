"""The requested check, the baggage kind and the actual location are distinct."""

from enum import StrEnum


class BaggageType(StrEnum):
    CABIN = "cabin"
    CHECKED = "checked"


class Intent(StrEnum):
    CHECK_CABIN_ITEM = "check_cabin_item"
    CHECK_CHECKED_ITEM = "check_checked_item"
    CHECK_CABIN_BAGGAGE = "check_cabin_baggage"
    CHECK_CHECKED_BAGGAGE = "check_checked_baggage"

    @property
    def baggage_type(self) -> BaggageType:
        if self in (self.CHECK_CABIN_ITEM, self.CHECK_CABIN_BAGGAGE):
            return BaggageType.CABIN
        return BaggageType.CHECKED

    @property
    def whole_baggage(self) -> bool:
        return self in (self.CHECK_CABIN_BAGGAGE, self.CHECK_CHECKED_BAGGAGE)


class ItemLocation(StrEnum):
    ON_PERSON = "on_person"
    PERSONAL_ITEM = "personal_item"
    CABIN = "cabin"
    CHECKED = "checked"
