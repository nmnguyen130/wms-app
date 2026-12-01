from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SOLineInput(BaseModel):
    product_id: UUID
    ordered_qty: Decimal = Field(gt=0)
    unit_price: Decimal = Field(ge=0)


class SalesOrderCreate(BaseModel):
    customer_id: UUID
    warehouse_id: UUID
    lines: list[SOLineInput] = Field(min_length=1)


class SOLineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    product_id: UUID
    ordered_qty: Decimal
    reserved_qty: Decimal
    shipped_qty: Decimal
    unit_price: Decimal


class PickTaskLineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    so_line_id: UUID
    stock_balance_id: UUID
    requested_qty: Decimal
    picked_qty: Decimal


class PickTaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_code: str
    sales_order_id: UUID
    warehouse_id: UUID
    assigned_to: UUID | None
    status: str
    lines: list[PickTaskLineResponse] = []


class SalesOrderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    so_code: str
    customer_id: UUID
    warehouse_id: UUID
    status: str
    total_amount: Decimal
    created_by: UUID
    lines: list[SOLineResponse] = []
    pick_tasks: list[PickTaskResponse] = []
    created_at: datetime


class AllocateOrderRequest(BaseModel):
    assigned_picker_id: UUID | None = None


class PickLineConfirmInput(BaseModel):
    pick_line_id: UUID
    picked_qty: Decimal = Field(gt=0)


class PickTaskCompleteRequest(BaseModel):
    lines: list[PickLineConfirmInput] = Field(min_length=1)


class ShipmentCreate(BaseModel):
    sales_order_id: UUID
    pick_task_id: UUID
    carrier: str = Field(default="DEFAULT", min_length=1, max_length=100)
    tracking_number: str | None = None


class ShipmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    shipment_code: str
    sales_order_id: UUID
    pick_task_id: UUID
    warehouse_id: UUID
    carrier: str
    tracking_number: str | None
    status: str
    shipped_by: UUID | None
    shipped_at: datetime | None
    created_at: datetime
