from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.samples.model import SampleCategory


class SampleCreate(BaseModel):
    warehouse_id: UUID
    vault_location_id: UUID
    source_location_id: UUID | None = None  # draw from stock if set
    product_id: UUID
    lot_id: UUID | None = None
    category: SampleCategory = SampleCategory.QC_RETENTION
    initial_qty: Decimal = Field(gt=0)
    expiry_date: date | None = None


class SampleLoanCreate(BaseModel):
    borrower_id: UUID | None = None
    loan_qty: Decimal = Field(gt=0)
    purpose: str = Field(min_length=3, max_length=200)
    due_days: int = Field(default=7, ge=1, le=90)


class SampleLoanReturnRequest(BaseModel):
    returned_qty: Decimal = Field(ge=0)
    consumed_qty: Decimal = Field(default=Decimal("0"), ge=0)
    return_note: str | None = None


class SampleDisposeRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class SampleLoanResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    loan_code: str
    sample_id: UUID
    borrower_id: UUID
    issued_by: UUID
    purpose: str
    loan_qty: Decimal
    returned_qty: Decimal
    consumed_qty: Decimal
    status: str
    due_at: datetime
    returned_at: datetime | None
    return_note: str | None
    created_at: datetime


class SampleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    sample_code: str
    warehouse_id: UUID
    vault_location_id: UUID
    product_id: UUID
    lot_id: UUID | None
    category: str
    initial_qty: Decimal
    available_qty: Decimal
    loaned_qty: Decimal
    expiry_date: date | None
    status: str
    custodian_id: UUID
    disposal_reason: str | None
    loans: list[SampleLoanResponse] = []
    created_at: datetime
