from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel


class WorkOverdueItem(BaseModel):
    work_order_id: int
    warehouse_id: int
    code: str
    work_type: str
    status: str
    priority: int
    assigned_to: int | None
    due_at: datetime
    overdue_hours: float


class LotTraceItem(BaseModel):
    ledger_id: int
    txn_id: UUID
    warehouse_id: int
    product_id: int
    sku: str
    product_name: str
    lot_id: int | None
    lot_number: str | None
    expiry_date: date | None
    location_id: int
    location_code: str
    stock_status: str
    qty_change: Decimal
    balance_after: Decimal
    movement_type: str
    source_type: str
    source_id: int
    source_code: str | None
    reason_code: str | None
    performed_by: int
    performed_by_name: str
    note: str | None
    created_at: datetime


class InventoryAgingItem(BaseModel):
    balance_id: int
    location_id: int
    location_code: str
    product_id: int
    sku: str
    product_name: str
    lot_id: int | None
    lot_number: str | None
    expiry_date: date | None
    days_until_expiry: int | None
    status: str
    on_hand_qty: Decimal
    reserved_qty: Decimal


class MaintenanceDowntimeItem(BaseModel):
    asset_id: int
    asset_code: str
    asset_name: str
    asset_type: str
    order_count: int
    total_downtime_hours: float
    total_parts_cost: Decimal
