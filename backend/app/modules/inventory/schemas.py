from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.inventory.model import LotQCStatus, MovementType, StockStatus


class LotCreate(BaseModel):
    product_id: UUID
    lot_number: str = Field(min_length=1, max_length=100)
    supplier_id: UUID | None = None
    manufactured_date: date | None = None
    expiry_date: date | None = None
    qc_status: LotQCStatus = LotQCStatus.PASSED


class LotResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    product_id: UUID
    supplier_id: UUID | None
    lot_number: str
    manufactured_date: date | None
    expiry_date: date | None
    qc_status: str
    is_active: bool
    created_at: datetime


class StockBalanceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    warehouse_id: UUID
    location_id: UUID
    product_id: UUID
    lot_id: UUID | None
    on_hand_qty: Decimal
    reserved_qty: Decimal
    available_qty: Decimal
    status: str
    version: int
    last_counted_at: datetime | None = None


class StockLedgerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    warehouse_id: UUID
    location_id: UUID
    product_id: UUID
    lot_id: UUID | None
    movement_type: str
    reference_type: str
    reference_code: str
    reference_id: UUID | None = None
    qty_change: Decimal
    balance_after: Decimal
    performed_by: UUID
    note: str | None
    created_at: datetime


class StockTransferRequest(BaseModel):
    product_id: UUID
    lot_id: UUID | None = None
    from_location_id: UUID
    to_location_id: UUID
    qty: Decimal = Field(gt=0)
    note: str | None = None


class StockAdjustmentRequest(BaseModel):
    location_id: UUID
    product_id: UUID
    lot_id: UUID | None = None
    qty_change: Decimal  # signed
    status: StockStatus = StockStatus.AVAILABLE
    note: str | None = None

    @model_validator(mode="after")
    def non_zero(self) -> "StockAdjustmentRequest":
        if self.qty_change == 0:
            raise ValueError("qty_change must not be zero")
        return self


class CycleCountCreate(BaseModel):
    warehouse_id: UUID
    location_id: UUID | None = None
    note: str | None = None


class CycleCountItemSubmit(BaseModel):
    stock_balance_id: UUID
    counted_qty: Decimal = Field(ge=0)


class CycleCountSubmit(BaseModel):
    items: list[CycleCountItemSubmit] = Field(min_length=1)


class CycleCountItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    stock_balance_id: UUID
    system_qty: Decimal
    counted_qty: Decimal | None
    variance_qty: Decimal


class CycleCountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    count_code: str
    warehouse_id: UUID
    location_id: UUID | None
    status: str
    created_by: UUID
    counted_by: UUID | None
    approved_by: UUID | None
    note: str | None
    created_at: datetime
    items: list[CycleCountItemResponse] = []
