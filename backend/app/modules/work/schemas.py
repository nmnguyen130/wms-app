from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

WorkType = Literal[
    "RECEIVE",
    "QC",
    "PUTAWAY",
    "PICK",
    "PACK",
    "DISPATCH",
    "MOVE",
    "REPLENISH",
    "COUNT",
]
ExceptionType = Literal[
    "SHORT_RECEIPT",
    "OVER_RECEIPT",
    "WRONG_ITEM",
    "DAMAGED_GOODS",
    "QC_FAILED",
    "SHORT_PICK",
    "LOCATION_EMPTY",
    "COUNT_VARIANCE",
    "MISSING_INVENTORY",
    "DELIVERY_FAILED",
    "OTHER",
]
ResolutionType = Literal[
    "RECOUNT",
    "REALLOCATE",
    "BACKORDER",
    "ADJUSTMENT",
    "SUPPLIER_RETURN",
    "SCRAP",
    "REDISPATCH",
    "NO_ACTION",
    "OTHER",
]


class WorkTaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    work_order_id: int
    line_no: int
    source_balance_id: int
    to_location_id: int | None
    expected_qty: Decimal
    actual_qty: Decimal | None
    actual_to_location_id: int | None
    status: str
    executed_by: int | None
    executed_at: datetime | None
    skip_reason: str | None
    receipt_line_id: int | None
    sales_order_line_id: int | None
    return_line_id: int | None
    created_at: datetime


class WorkOrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    code: str
    work_type: str
    status: str
    priority: int
    receipt_id: int | None
    sales_order_id: int | None
    shipment_id: int | None
    return_order_id: int | None
    cycle_count_id: int | None
    requires_review: bool
    created_by: int
    assigned_to: int | None
    assigned_by: int | None
    completed_by: int | None
    reviewed_by: int | None
    due_at: datetime | None
    assigned_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    reviewed_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    note: str | None
    created_at: datetime
    updated_at: datetime


class OperationExceptionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    code: str
    exception_type: str
    status: str
    work_order_id: int | None
    work_task_id: int | None
    receipt_line_id: int | None
    shipment_id: int | None
    product_id: int | None
    lot_id: int | None
    location_id: int | None
    expected_qty: Decimal | None
    actual_qty: Decimal | None
    description: str
    reported_by: int
    reported_at: datetime
    resolution_type: str | None
    resolution_note: str | None
    resolved_by: int | None
    resolved_at: datetime | None
    adjustment_id: int | None
    created_at: datetime
    updated_at: datetime


class WorkOrderDetailRead(WorkOrderRead):
    tasks: list[WorkTaskRead] = Field(default_factory=list)
    exceptions: list[OperationExceptionRead] = Field(default_factory=list)


class MoveTaskInput(BaseModel):
    source_location_id: int
    to_location_id: int
    product_id: int
    lot_id: int | None = None
    qty: Decimal = Field(..., gt=0)


class MoveWorkOrderCreate(BaseModel):
    priority: int = Field(5, ge=1, le=10)
    due_at: datetime | None = None
    note: str | None = None
    is_order_putback: bool = False
    tasks: list[MoveTaskInput] = Field(..., min_length=1)


class WorkOrderUpdate(BaseModel):
    priority: int | None = Field(None, ge=1, le=10)
    due_at: datetime | None = None
    note: str | None = None


class AssignWorkOrderRequest(BaseModel):
    assigned_to: int
    reason: str | None = Field(None, max_length=500)


class ReviewWorkOrderRequest(BaseModel):
    approve: bool = True
    note: str | None = None


class CancelWorkOrderRequest(BaseModel):
    cancel_reason: str = Field(..., min_length=1, max_length=500)


class CloseShortWorkOrderRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)


class CompleteTaskRequest(BaseModel):
    actual_qty: Decimal = Field(..., ge=0)
    actual_to_location_id: int | None = None


class SkipTaskRequest(BaseModel):
    skip_reason: str = Field(..., min_length=1, max_length=500)


class ExceptionCreate(BaseModel):
    exception_type: ExceptionType
    description: str = Field(..., min_length=1, max_length=1000)
    work_order_id: int | None = None
    work_task_id: int | None = None
    receipt_line_id: int | None = None
    shipment_id: int | None = None
    product_id: int | None = None
    lot_id: int | None = None
    location_id: int | None = None
    expected_qty: Decimal | None = None
    actual_qty: Decimal | None = None


class ResolveExceptionRequest(BaseModel):
    resolution_type: ResolutionType
    resolution_note: str = Field(..., min_length=1, max_length=1000)
    adjustment_id: int | None = None


class DismissExceptionRequest(BaseModel):
    resolution_note: str = Field(..., min_length=1, max_length=1000)


class UserWorkloadRead(BaseModel):
    warehouse_id: int
    user_id: int
    assigned_orders: int
    in_progress_orders: int
    overdue_orders: int
    pending_tasks: int
