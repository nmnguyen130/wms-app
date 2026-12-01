from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CategoryCreate(BaseModel):
    code: str = Field(min_length=2, max_length=50)
    name: str = Field(min_length=2, max_length=120)
    description: str | None = None


class CategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def at_least_one(self) -> "CategoryUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")
        return self


class CategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    description: str | None
    is_active: bool
    created_at: datetime


class ProductCreate(BaseModel):
    sku: str = Field(min_length=2, max_length=64)
    barcode: str | None = Field(default=None, max_length=100)
    name: str = Field(min_length=2, max_length=255)
    description: str | None = None
    category_id: UUID | None = None
    uom: str = Field(default="PCS", min_length=1, max_length=30)
    unit_price: Decimal = Field(default=Decimal("0"), ge=0)
    reorder_point: Decimal = Field(default=Decimal("0"), ge=0)
    requires_lot: bool = False
    requires_qc: bool = False


class ProductUpdate(BaseModel):
    barcode: str | None = Field(default=None, max_length=100)
    name: str | None = Field(default=None, min_length=2, max_length=255)
    description: str | None = None
    category_id: UUID | None = None
    uom: str | None = Field(default=None, min_length=1, max_length=30)
    unit_price: Decimal | None = Field(default=None, ge=0)
    reorder_point: Decimal | None = Field(default=None, ge=0)
    requires_lot: bool | None = None
    requires_qc: bool | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def at_least_one(self) -> "ProductUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")
        return self


class ProductResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    sku: str
    barcode: str | None
    name: str
    description: str | None
    category_id: UUID | None
    uom: str
    unit_price: Decimal
    reorder_point: Decimal
    requires_lot: bool
    requires_qc: bool
    is_active: bool
    created_at: datetime
