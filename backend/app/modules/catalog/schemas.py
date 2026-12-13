from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CategoryCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = None

    @field_validator("code")
    @classmethod
    def _norm_code(cls, v: str) -> str:
        return v.strip().upper()


class CategoryUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    is_active: bool | None = None


class CategoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    description: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class UomCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=32)
    name: str = Field(..., min_length=1, max_length=100)
    decimals: int = Field(0, ge=0, le=4)

    @field_validator("code")
    @classmethod
    def _norm_code(cls, v: str) -> str:
        return v.strip().upper()


class UomRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    name: str
    decimals: int
    created_at: datetime


class ProductUomCreate(BaseModel):
    uom_code: str = Field(..., min_length=1, max_length=32)
    base_qty: Decimal = Field(..., gt=0)
    barcode: str | None = Field(None, min_length=1, max_length=128)
    weight_kg: Decimal | None = Field(None, ge=0)

    @field_validator("uom_code")
    @classmethod
    def _norm_uom(cls, v: str) -> str:
        return v.strip().upper()


class ProductUomUpdate(BaseModel):
    base_qty: Decimal | None = Field(None, gt=0)
    barcode: str | None = Field(None, min_length=1, max_length=128)
    weight_kg: Decimal | None = Field(None, ge=0)


class ProductUomRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    product_id: int
    uom_code: str
    base_qty: Decimal
    barcode: str | None
    weight_kg: Decimal | None
    created_at: datetime


class ProductCreate(BaseModel):
    category_id: int | None = None
    sku: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=250)
    description: str | None = None
    base_uom: str = Field(..., min_length=1, max_length=32)
    base_barcode: str | None = Field(None, min_length=1, max_length=128)
    base_weight_kg: Decimal | None = Field(None, ge=0)
    unit_price: Decimal = Field(Decimal("0"), ge=0)
    cost_price: Decimal = Field(Decimal("0"), ge=0)
    requires_lot: bool = False
    requires_expiry: bool = False
    requires_qc: bool = False
    additional_uoms: list[ProductUomCreate] = Field(default_factory=list)

    @field_validator("sku", "base_uom")
    @classmethod
    def _norm_upper(cls, v: str) -> str:
        return v.strip().upper()

    @model_validator(mode="after")
    def _check_expiry_lot(self) -> "ProductCreate":
        if self.requires_expiry and not self.requires_lot:
            raise ValueError("requires_expiry requires requires_lot=True")
        return self


class ProductUpdate(BaseModel):
    category_id: int | None = None
    name: str | None = Field(None, min_length=1, max_length=250)
    description: str | None = None
    unit_price: Decimal | None = Field(None, ge=0)
    cost_price: Decimal | None = Field(None, ge=0)
    requires_lot: bool | None = None
    requires_expiry: bool | None = None
    requires_qc: bool | None = None
    is_active: bool | None = None


class ProductRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    category_id: int | None
    sku: str
    name: str
    description: str | None
    base_uom: str
    unit_price: Decimal
    cost_price: Decimal
    requires_lot: bool
    requires_expiry: bool
    requires_qc: bool
    is_active: bool
    created_at: datetime
    updated_at: datetime


class ProductDetailRead(ProductRead):
    uoms: list[ProductUomRead] = Field(default_factory=list)


class BarcodeLookupRead(BaseModel):
    product: ProductRead
    uom_code: str
    base_qty: Decimal
    barcode: str


class LotCreate(BaseModel):
    product_id: int
    lot_number: str = Field(..., min_length=1, max_length=128)
    supplier_id: int | None = None
    manufactured_date: date | None = None
    expiry_date: date | None = None

    @field_validator("lot_number")
    @classmethod
    def _strip_lot(cls, v: str) -> str:
        return v.strip()

    @model_validator(mode="after")
    def _check_dates(self) -> "LotCreate":
        if (
            self.expiry_date is not None
            and self.manufactured_date is not None
            and self.expiry_date < self.manufactured_date
        ):
            raise ValueError("expiry_date must be >= manufactured_date")
        return self


class LotRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    product_id: int
    lot_number: str
    supplier_id: int | None
    manufactured_date: date | None
    expiry_date: date | None
    created_at: datetime
