from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

StockStatus = Literal["AVAILABLE", "QC_HOLD", "QUARANTINE", "DAMAGED"]
AdjustmentReasonCode = Literal[
    "DAMAGE",
    "LOSS",
    "FOUND",
    "EXPIRED",
    "COUNT_VARIANCE",
    "DATA_CORRECTION",
    "MAINTENANCE_USE",
    "STATUS_CHANGE",
    "OTHER",
]


class StockBalanceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    location_id: int
    product_id: int
    lot_id: int | None
    status: str
    on_hand_qty: Decimal
    reserved_qty: Decimal
    available_qty: Decimal
    version: int
    updated_at: datetime


class StockBalanceSummaryRead(BaseModel):
    product_id: int
    total_on_hand: Decimal
    total_reserved: Decimal
    available_qty: Decimal
    qc_hold_qty: Decimal
    quarantine_qty: Decimal
    damaged_qty: Decimal


class StockLedgerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    txn_id: UUID
    warehouse_id: int
    balance_id: int
    location_id: int
    product_id: int
    lot_id: int | None
    stock_status: str
    qty_change: Decimal
    balance_after: Decimal
    movement_type: str
    source_type: str
    source_id: int
    source_code: str | None
    reason_code: str | None
    performed_by: int
    note: str | None
    created_at: datetime


class StatusChangeRequest(BaseModel):
    location_id: int
    product_id: int
    lot_id: int | None = None
    from_status: StockStatus
    to_status: StockStatus
    qty: Decimal = Field(..., gt=0)
    note: str | None = None

    @model_validator(mode="after")
    def _distinct_status(self) -> "StatusChangeRequest":
        if self.from_status == self.to_status:
            raise ValueError("from_status and to_status must differ")
        return self


class AdjustmentLineInput(BaseModel):
    location_id: int
    product_id: int
    lot_id: int | None = None
    stock_status: StockStatus = "AVAILABLE"
    qty_delta: Decimal
    note: str | None = None

    @field_validator("qty_delta")
    @classmethod
    def _nonzero(cls, v: Decimal) -> Decimal:
        if v == 0:
            raise ValueError("qty_delta cannot be zero")
        return v


class AdjustmentCreate(BaseModel):
    reason_code: AdjustmentReasonCode
    approval_required: bool = True
    note: str | None = None
    lines: list[AdjustmentLineInput] = Field(..., min_length=1)


class AdjustmentUpdate(BaseModel):
    reason_code: AdjustmentReasonCode | None = None
    approval_required: bool | None = None
    note: str | None = None
    lines: list[AdjustmentLineInput] | None = Field(None, min_length=1)


class AdjustmentLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    line_no: int
    location_id: int
    product_id: int
    lot_id: int | None
    stock_status: str
    qty_delta: Decimal
    note: str | None


class AdjustmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    code: str
    status: str
    reason_code: str
    approval_required: bool
    note: str | None
    created_by: int
    submitted_at: datetime | None
    approved_by: int | None
    approved_at: datetime | None
    posted_at: datetime | None
    rejection_reason: str | None
    created_at: datetime
    updated_at: datetime


class AdjustmentDetailRead(AdjustmentRead):
    lines: list[AdjustmentLineRead] = Field(default_factory=list)


class RejectAdjustmentRequest(BaseModel):
    rejection_reason: str = Field(..., min_length=1, max_length=500)


class IntegrityCheckResult(BaseModel):
    balance_vs_ledger_mismatches: list[int]
    reservation_vs_tasks_mismatches: list[int]
    unbalanced_move_txns: list[UUID]
    so_line_counter_mismatches: list[int]
    is_healthy: bool
