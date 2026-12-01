from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.inbound.model import QCStatus


class POLineInput(BaseModel):
    product_id: UUID
    ordered_qty: Decimal = Field(gt=0)
    unit_price: Decimal = Field(ge=0)


class PurchaseOrderCreate(BaseModel):
    supplier_id: UUID
    warehouse_id: UUID
    expected_date: date | None = None
    lines: list[POLineInput] = Field(min_length=1)


class POLineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    product_id: UUID
    ordered_qty: Decimal
    received_qty: Decimal
    unit_price: Decimal


class PurchaseOrderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    po_code: str
    supplier_id: UUID
    warehouse_id: UUID
    status: str
    expected_date: date | None
    total_amount: Decimal
    created_by: UUID
    lines: list[POLineResponse] = []
    created_at: datetime


class ReceiptLineInput(BaseModel):
    po_line_id: UUID
    received_qty: Decimal = Field(gt=0)
    lot_id: UUID | None = None


class GoodsReceiptCreate(BaseModel):
    purchase_order_id: UUID
    receiving_location_id: UUID
    note: str | None = None
    lines: list[ReceiptLineInput] = Field(min_length=1)


class QCLineInput(BaseModel):
    receipt_line_id: UUID
    accepted_qty: Decimal = Field(ge=0)
    rejected_qty: Decimal = Field(default=Decimal("0"), ge=0)
    qc_status: QCStatus
    qc_note: str | None = None


class GoodsReceiptInspectRequest(BaseModel):
    inspections: list[QCLineInput] = Field(min_length=1)


class PutawayCompleteRequest(BaseModel):
    to_location_id: UUID


class ReceiptLineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    po_line_id: UUID
    product_id: UUID
    lot_id: UUID | None
    received_qty: Decimal
    accepted_qty: Decimal
    rejected_qty: Decimal
    qc_status: str
    qc_note: str | None


class PutawayTaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_code: str
    receipt_id: UUID
    receipt_line_id: UUID
    from_location_id: UUID
    to_location_id: UUID | None
    qty: Decimal
    status: str
    completed_by: UUID | None


class GoodsReceiptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    receipt_code: str
    purchase_order_id: UUID
    warehouse_id: UUID
    receiving_location_id: UUID
    status: str
    received_by: UUID
    completed_at: datetime | None
    note: str | None
    lines: list[ReceiptLineResponse] = []
    putaway_tasks: list[PutawayTaskResponse] = []
    created_at: datetime
