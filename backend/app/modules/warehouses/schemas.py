from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.warehouses.model import LocationZoneType


class WarehouseCreate(BaseModel):
    code: str = Field(min_length=2, max_length=50)
    name: str = Field(min_length=2, max_length=120)
    address: str | None = None


class WarehouseUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    address: str | None = None
    is_active: bool | None = None


class WarehouseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    address: str | None
    is_active: bool
    created_at: datetime


class LocationCreate(BaseModel):
    warehouse_id: UUID | None = None
    parent_id: UUID | None = None
    code: str = Field(min_length=1, max_length=50)
    name: str | None = None
    barcode: str | None = Field(default=None, max_length=100)
    zone_type: LocationZoneType
    can_store_inventory: bool = True
    max_capacity: Decimal | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def default_name(self) -> "LocationCreate":
        if not self.name:
            self.name = self.code
        return self


class LocationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    barcode: str | None = Field(default=None, max_length=100)
    zone_type: LocationZoneType | None = None
    can_store_inventory: bool | None = None
    max_capacity: Decimal | None = Field(default=None, gt=0)
    is_active: bool | None = None
    parent_id: UUID | None = None


class LocationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    warehouse_id: UUID
    parent_id: UUID | None
    parent_code: str | None = None
    code: str
    name: str
    barcode: str | None
    zone_type: str
    can_store_inventory: bool
    max_capacity: Decimal | None
    is_active: bool
    created_at: datetime


class LocationTreeNode(BaseModel):
    """Nested location tree for WMS UI."""

    id: UUID
    code: str
    name: str
    zone_type: str
    parent_id: UUID | None
    can_store_inventory: bool
    is_active: bool
    children: list["LocationTreeNode"] = []
