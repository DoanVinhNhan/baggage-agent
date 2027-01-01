"""Only include passenger context relevant to the current check."""

from enum import StrEnum

from .attribute import Description, Flag
from .base import DomainModel
from .trip import Allowance


class PassengerType(StrEnum):
    ADULT = "adult"
    CHILD = "child"
    INFANT = "infant"


class PassengerContext(DomainModel):
    passenger_type: PassengerType | None = None
    accompanied_infant: Flag = Flag()
    mobility_assistance: Flag = Flag()
    medical_requirements: Description = Description()
    membership_benefits: Description = Description()
    special_entitlement: Allowance | None = None
