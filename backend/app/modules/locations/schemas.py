from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

LocationType = Literal[
    "RECEIVING",
    "STORAGE",
    "PICKING",
    "STAGING",
    "PACKING",
    "QC_HOLD",
    "QUARANTINE",
    "RETURNS",
]


class LocationCreate(BaseModel):
    parent_id: int | None = None
    code: str = Field(..., min_length=1, max_length=64)
    name: str | None = Field(None, max_length=200)
    barcode: str | None = Field(None, min_length=1, max_length=128)
    location_type: LocationType
    can_store_inventory: bool = True
    is_pickable: bool = False
    pick_sequence: int | None = Field(None, ge=0)
    max_capacity: Decimal | None = Field(None, gt=0)

    @field_validator("code")
    @classmethod
    def _norm_code(cls, v: str) -> str:
        return v.strip().upper()

    @model_validator(mode="after")
    def _check_pickable(self) -> "LocationCreate":
        if self.is_pickable:
            if not self.can_store_inventory:
                raise ValueError("is_pickable requires can_store_inventory=True")
            if self.location_type not in ("STORAGE", "PICKING"):
                raise ValueError("is_pickable is only allowed for STORAGE or PICKING locations")
        return self


class LocationUpdate(BaseModel):
    parent_id: int | None = None
    name: str | None = Field(None, max_length=200)
    barcode: str | None = Field(None, min_length=1, max_length=128)
    can_store_inventory: bool | None = None
    is_pickable: bool | None = None
    pick_sequence: int | None = Field(None, ge=0)
    max_capacity: Decimal | None = Field(None, gt=0)
    is_active: bool | None = None


class LocationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    parent_id: int | None
    code: str
    name: str | None
    barcode: str | None
    location_type: str
    can_store_inventory: bool
    is_pickable: bool
    pick_sequence: int | None
    max_capacity: Decimal | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class LocationTreeNode(LocationRead):
    children: list["LocationTreeNode"] = Field(default_factory=list)
