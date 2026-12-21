"""A distinct item or a homogeneous group with the same attributes."""

from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .attribute import (
    Charge,
    Description,
    Energy,
    Flag,
    Length,
    LiquidAmount,
    Measurement,
    Quantity,
    Voltage,
    Volume,
    Weight,
)
from .base import DomainModel, RawText, Text, unique_ids
from .category import ItemClassification
from .intent import ItemLocation


class BatteryProperties(DomainModel):
    battery_chemistry: Description = Description()
    capacity_wh: Energy = Energy()
    capacity_mah: Charge = Charge()
    voltage_v: Voltage = Voltage()
    installed: Flag = Flag()
    battery_removable: Flag = Flag()
    battery_condition: Description = Description()
    terminal_protection: Flag = Flag()


class LiquidProperties(DomainModel):
    container_volume_ml: Volume = Volume()
    actual_volume_ml: LiquidAmount = LiquidAmount()
    total_volume_ml: LiquidAmount = LiquidAmount()
    physical_state: Description = Description()

    @model_validator(mode="after")
    def check_content(self) -> Self:
        capacity, actual = self.container_volume_ml.value, self.actual_volume_ml.value
        if capacity is not None and actual is not None and actual > capacity:
            raise ValueError("actual content exceeds container capacity")
        total = self.total_volume_ml.value
        if actual is not None and total is not None and total < actual:
            raise ValueError(
                "total content cannot be less than one container's content"
            )
        return self


class SharpProperties(DomainModel):
    blade_length_cm: Length = Length()
    total_length_cm: Length = Length()
    item_subtype: Description = Description()

    @model_validator(mode="after")
    def check_blade(self) -> Self:
        blade, total = self.blade_length_cm.value, self.total_length_cm.value
        if blade is not None and total is not None and blade > total:
            raise ValueError("blade exceeds total length")
        return self


class PackagingProperties(DomainModel):
    sealed: Flag = Flag()
    leakproof: Flag = Flag()
    sheathed: Flag = Flag()
    protected_from_damage: Flag = Flag()
    accidental_activation_prevented: Flag = Flag()


class AlcoholByVolume(Measurement):
    value: Annotated[Decimal, Field(ge=0, le=100)] | None = None
    unit: Literal["%"] = "%"


class AlcoholProperties(DomainModel):
    abv_percent: AlcoholByVolume = AlcoholByVolume()


class Item(DomainModel):
    item_id: Text
    raw_name: RawText
    normalized_name: Text | None = None
    classifications: tuple[ItemClassification, ...] = ()
    quantity: Quantity = Quantity()
    weight_kg: Weight = Weight()
    powered_off: Flag = Flag()
    alcohol: AlcoholProperties | None = None
    location: ItemLocation | None = None
    battery: BatteryProperties | None = None
    liquid: LiquidProperties | None = None
    sharp: SharpProperties | None = None
    packaging: PackagingProperties | None = None

    @model_validator(mode="after")
    def validate_item(self) -> Self:
        unique_ids(tuple(c.category_id for c in self.classifications), "category_id")
        if self.liquid and self.quantity.value is not None:
            capacity = self.liquid.container_volume_ml.value
            total = self.liquid.total_volume_ml.value
            if (
                capacity is not None
                and total is not None
                and total > capacity * self.quantity.value
            ):
                raise ValueError("total content exceeds capacity of all containers")
        return self
