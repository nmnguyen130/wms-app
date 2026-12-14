from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.work.schemas import WorkOrderRead

ReturnType = Literal["CUSTOMER", "SUPPLIER"]
ReturnReasonCode = Literal[
    "DEFECTIVE",
    "DAMAGED",
    "WRONG_ITEM",
    "EXPIRED",
    "OVERSHIPPED",
    "CUSTOMER_REMORSE",
    "DELIVERY_FAILED",
    "OTHER",
]
ReturnDisposition = Literal["RESTOCK", "QUARANTINE", "SCRAP"]


class ReturnOrderLineInput(BaseModel):
    product_id: int
    lot_id: int | None = None
    sales_order_line_id: int | None = None
    expected_qty: Decimal = Field(..., gt=0)
    note: str | None = None


class ReturnOrderCreate(BaseModel):
    return_type: ReturnType
    partner_id: int
    sales_order_id: int | None = None
    receipt_id: int | None = None
    reason_code: ReturnReasonCode
    location_id: int | None = None
    note: str | None = None
    lines: list[ReturnOrderLineInput] = Field(..., min_length=1)


class ReturnApproveRequest(BaseModel):
    location_id: int | None = None


class ReturnRejectCancelRequest(BaseModel):
    cancel_reason: str = Field(..., min_length=1, max_length=500)


class ReturnReceiveLineRequest(BaseModel):
    qty: Decimal = Field(..., gt=0)
    lot_id: int | None = None
    lot_number: str | None = None
    manufactured_date: date | None = None
    expiry_date: date | None = None
    note: str | None = None


class ReturnDispositionRequest(BaseModel):
    disposition: ReturnDisposition
    note: str | None = None


class ReturnOrderLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    return_order_id: int
    line_no: int
    product_id: int
    lot_id: int | None
    sales_order_line_id: int | None
    expected_qty: Decimal
    actual_qty: Decimal
    disposition: str | None
    note: str | None
    created_at: datetime


class ReturnOrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    code: str
    return_type: str
    status: str
    partner_id: int
    sales_order_id: int | None
    receipt_id: int | None
    reason_code: str
    location_id: int | None
    note: str | None
    created_by: int
    approved_by: int | None
    approved_at: datetime | None
    completed_at: datetime | None
    cancel_reason: str | None
    created_at: datetime
    updated_at: datetime


class ReturnOrderDetailRead(ReturnOrderRead):
    lines: list[ReturnOrderLineRead] = Field(default_factory=list)
    work_orders: list[WorkOrderRead] = Field(default_factory=list)
