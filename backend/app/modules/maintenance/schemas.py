from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

AssetType = Literal[
    "FORKLIFT",
    "PALLET_JACK",
    "SCANNER",
    "PRINTER",
    "CONVEYOR",
    "RACKING",
    "VEHICLE",
    "OTHER",
]
AssetStatus = Literal["AVAILABLE", "IN_MAINTENANCE", "OUT_OF_SERVICE", "RETIRED"]
MaintenanceOrderType = Literal["PREVENTIVE", "CORRECTIVE", "INSPECTION"]


class AssetCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=255)
    asset_type: AssetType
    serial_number: str | None = None
    license_plate: str | None = None
    capacity_kg: Decimal | None = Field(None, gt=0)
    commissioned_on: date | None = None
    note: str | None = None


class AssetUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    serial_number: str | None = None
    license_plate: str | None = None
    capacity_kg: Decimal | None = Field(None, gt=0)
    commissioned_on: date | None = None
    note: str | None = None


class AssetStatusChangeRequest(BaseModel):
    status: Literal["AVAILABLE", "OUT_OF_SERVICE", "RETIRED"]
    note: str | None = None


class AssetAssignmentCreate(BaseModel):
    user_id: int


class AssetAssignmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    asset_id: int
    user_id: int
    assigned_by: int
    assigned_at: datetime
    released_at: datetime | None
    created_at: datetime


class AssetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    code: str
    name: str
    asset_type: str
    serial_number: str | None
    license_plate: str | None
    capacity_kg: Decimal | None
    status: str
    commissioned_on: date | None
    note: str | None
    created_at: datetime
    updated_at: datetime


class AssetDetailRead(AssetRead):
    active_assignment: AssetAssignmentRead | None = None


class MaintenancePlanCreate(BaseModel):
    asset_id: int
    title: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    interval_days: int = Field(..., gt=0)
    lead_days: int = Field(7, ge=0)
    next_due_date: date
    is_active: bool = True


class MaintenancePlanUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = None
    interval_days: int | None = Field(None, gt=0)
    lead_days: int | None = Field(None, ge=0)
    next_due_date: date | None = None
    is_active: bool | None = None


class MaintenancePlanRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    asset_id: int
    title: str
    description: str | None
    interval_days: int
    lead_days: int
    next_due_date: date
    last_completed_on: date | None
    is_active: bool
    created_by: int
    created_at: datetime
    updated_at: datetime


class MaintenanceOrderCreate(BaseModel):
    asset_id: int
    order_type: Literal["CORRECTIVE", "INSPECTION"] = "CORRECTIVE"
    priority: int = Field(5, ge=1, le=10)
    title: str = Field(..., min_length=1, max_length=255)
    description: str | None = None


class MaintenanceOrderRejectCancelRequest(BaseModel):
    cancel_reason: str = Field(..., min_length=1, max_length=500)


class MaintenanceOrderAssignRequest(BaseModel):
    assigned_to: int | None = None
    external_vendor: str | None = Field(None, min_length=1, max_length=255)
    scheduled_date: date | None = None


class MaintenanceOrderPartCreate(BaseModel):
    product_id: int | None = None
    location_id: int | None = None
    lot_id: int | None = None
    description: str = Field(..., min_length=1, max_length=255)
    qty: Decimal = Field(..., gt=0)
    unit_cost: Decimal = Field(Decimal("0"), ge=0)


class MaintenanceOrderPartRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    maintenance_order_id: int
    product_id: int | None
    description: str
    qty: Decimal
    unit_cost: Decimal
    created_by: int
    created_at: datetime


class MaintenanceOrderCompleteRequest(BaseModel):
    resolution_note: str | None = None


class MaintenanceOrderVerifyRequest(BaseModel):
    approve: bool = True
    note: str | None = None


class MaintenanceOrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    code: str
    asset_id: int
    plan_id: int | None
    order_type: str
    status: str
    priority: int
    title: str
    description: str | None
    requested_by: int
    requested_at: datetime
    approved_by: int | None
    approved_at: datetime | None
    assigned_to: int | None
    assigned_by: int | None
    assigned_at: datetime | None
    external_vendor: str | None
    scheduled_date: date | None
    started_at: datetime | None
    completed_by: int | None
    completed_at: datetime | None
    verified_by: int | None
    verified_at: datetime | None
    downtime_started_at: datetime | None
    downtime_ended_at: datetime | None
    resolution_note: str | None
    cancel_reason: str | None
    created_at: datetime
    updated_at: datetime


class MaintenanceOrderDetailRead(MaintenanceOrderRead):
    parts: list[MaintenanceOrderPartRead] = Field(default_factory=list)


class GenerateDuePlansResult(BaseModel):
    created_order_ids: list[int]
    created_count: int
