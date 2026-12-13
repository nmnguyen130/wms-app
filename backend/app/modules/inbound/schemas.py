from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PurchaseOrderLineInput(BaseModel):
    product_id: int
    ordered_qty: Decimal = Field(..., gt=0)
    over_receipt_pct: Decimal = Field(Decimal("0"), ge=0, le=100)
    unit_price: Decimal = Field(Decimal("0"), ge=0)


class PurchaseOrderCreate(BaseModel):
    supplier_id: int
    expected_date: date | None = None
    note: str | None = None
    lines: list[PurchaseOrderLineInput] = Field(..., min_length=1)


class PurchaseOrderUpdate(BaseModel):
    supplier_id: int | None = None
    expected_date: date | None = None
    note: str | None = None
    lines: list[PurchaseOrderLineInput] | None = Field(None, min_length=1)


class PurchaseOrderLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    line_no: int
    product_id: int
    ordered_qty: Decimal
    received_qty: Decimal
    over_receipt_pct: Decimal
    unit_price: Decimal
    created_at: datetime


class PurchaseOrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    supplier_id: int
    code: str
    status: str
    expected_date: date | None
    note: str | None
    created_by: int
    issued_by: int | None
    issued_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CloseShortPORequest(BaseModel):
    note: str = Field(..., min_length=1, max_length=500)


class ReceiptCreate(BaseModel):
    purchase_order_id: int
    receiving_location_id: int
    note: str | None = None


class ReceiptRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    purchase_order_id: int
    receiving_location_id: int
    code: str
    status: str
    note: str | None
    created_by: int
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PurchaseOrderDetailRead(PurchaseOrderRead):
    lines: list[PurchaseOrderLineRead] = Field(default_factory=list)
    receipts: list[ReceiptRead] = Field(default_factory=list)


class ReceiveLineRequest(BaseModel):
    po_line_id: int
    qty: Decimal = Field(..., gt=0)
    uom_code: str | None = None
    lot_number: str | None = Field(None, min_length=1, max_length=128)
    manufactured_date: date | None = None
    expiry_date: date | None = None


class ReceiptLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    receipt_id: int
    po_line_id: int
    product_id: int
    lot_id: int | None
    received_qty: Decimal
    accepted_qty: Decimal
    rejected_qty: Decimal
    qc_status: str
    reject_reason: str | None
    qc_note: str | None
    received_by: int
    inspected_by: int | None
    inspected_at: datetime | None
    created_at: datetime


class ReceiptDetailRead(ReceiptRead):
    lines: list[ReceiptLineRead] = Field(default_factory=list)


class QcInspectRequest(BaseModel):
    accepted_qty: Decimal = Field(..., ge=0)
    rejected_qty: Decimal = Field(..., ge=0)
    reject_reason: str | None = Field(None, max_length=500)
    qc_note: str | None = Field(None, max_length=1000)

    @model_validator(mode="after")
    def _check_reject_reason(self) -> "QcInspectRequest":
        if self.rejected_qty > 0 and not (self.reject_reason and self.reject_reason.strip()):
            raise ValueError("reject_reason is required when rejected_qty > 0")
        return self
