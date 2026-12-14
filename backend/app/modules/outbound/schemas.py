from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PackageType = Literal["CARTON", "PALLET", "CRATE", "OTHER"]


class SalesOrderLineInput(BaseModel):
    product_id: int
    ordered_qty: Decimal = Field(..., gt=0)
    unit_price: Decimal = Field(Decimal("0"), ge=0)


class SalesOrderCreate(BaseModel):
    customer_id: int
    priority: int = Field(5, ge=1, le=10)
    requested_ship_date: date | None = None
    ship_to_name: str | None = None
    ship_to_address: str | None = None
    ship_to_phone: str | None = None
    carrier_id: int | None = None
    note: str | None = None
    lines: list[SalesOrderLineInput] = Field(..., min_length=1)


class SalesOrderUpdate(BaseModel):
    customer_id: int | None = None
    priority: int | None = Field(None, ge=1, le=10)
    requested_ship_date: date | None = None
    ship_to_name: str | None = None
    ship_to_address: str | None = None
    ship_to_phone: str | None = None
    carrier_id: int | None = None
    note: str | None = None
    lines: list[SalesOrderLineInput] | None = Field(None, min_length=1)


class SalesOrderLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    line_no: int
    product_id: int
    ordered_qty: Decimal
    reserved_qty: Decimal
    picked_qty: Decimal
    shipped_qty: Decimal
    cancelled_qty: Decimal
    unit_price: Decimal
    created_at: datetime


class SalesOrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    customer_id: int
    code: str
    status: str
    priority: int
    requested_ship_date: date | None
    ship_to_name: str | None
    ship_to_address: str | None
    ship_to_phone: str | None
    carrier_id: int | None
    note: str | None
    created_by: int
    confirmed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CancelSalesOrderRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)
    putback_location_id: int | None = None


class ShipmentCreate(BaseModel):
    sales_order_id: int
    staging_location_id: int
    carrier_id: int | None = None
    note: str | None = None


class ShipmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    sales_order_id: int
    code: str
    status: str
    staging_location_id: int
    carrier_id: int | None
    delivery_trip_id: int | None
    stop_sequence: int | None
    tracking_number: str | None
    created_by: int
    shipped_by: int | None
    shipped_at: datetime | None
    delivered_at: datetime | None
    delivered_to_name: str | None
    pod_ref: str | None
    failure_reason: str | None
    note: str | None
    created_at: datetime
    updated_at: datetime


class SalesOrderDetailRead(SalesOrderRead):
    lines: list[SalesOrderLineRead] = Field(default_factory=list)
    shipments: list[ShipmentRead] = Field(default_factory=list)


class PackageCreate(BaseModel):
    code: str | None = Field(None, min_length=1, max_length=128)
    package_type: PackageType = "CARTON"
    parent_package_id: int | None = None
    gross_weight_kg: Decimal | None = Field(None, ge=0)


class PackageItemCreate(BaseModel):
    sales_order_line_id: int
    lot_id: int | None = None
    qty: Decimal = Field(..., gt=0)


class PackageItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    package_id: int
    sales_order_line_id: int
    product_id: int
    lot_id: int | None
    qty: Decimal
    packed_by: int
    created_at: datetime


class PackageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    shipment_id: int
    code: str
    package_type: str
    parent_package_id: int | None
    gross_weight_kg: Decimal | None
    created_by: int
    created_at: datetime


class PackageDetailRead(PackageRead):
    items: list[PackageItemRead] = Field(default_factory=list)


class ShipmentDetailRead(ShipmentRead):
    packages: list[PackageDetailRead] = Field(default_factory=list)


class AssignCarrierRequest(BaseModel):
    carrier_id: int
    tracking_number: str | None = Field(None, min_length=1, max_length=128)


class DeliverShipmentRequest(BaseModel):
    delivered_to_name: str | None = None
    pod_ref: str | None = None


class FailShipmentRequest(BaseModel):
    failure_reason: str = Field(..., min_length=1, max_length=500)


class RedispatchShipmentRequest(BaseModel):
    carrier_id: int | None = None
    tracking_number: str | None = Field(None, min_length=1, max_length=128)
    delivery_trip_id: int | None = None
    stop_sequence: int | None = Field(None, ge=1)


# --- Delivery Trips & Shipment Events (Phase 2) ---

ShipmentEventType = Literal[
    "PICKED_UP",
    "IN_TRANSIT",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "DELIVERY_ATTEMPT_FAILED",
    "EXCEPTION",
    "OTHER",
]
ShipmentEventSource = Literal["MANUAL", "CARRIER_API"]


class DeliveryTripCreate(BaseModel):
    vehicle_asset_id: int
    driver_user_id: int
    planned_date: date
    note: str | None = None


class DeliveryTripUpdate(BaseModel):
    vehicle_asset_id: int | None = None
    driver_user_id: int | None = None
    planned_date: date | None = None
    note: str | None = None


class DeliveryTripAttachShipmentRequest(BaseModel):
    shipment_id: int
    stop_sequence: int = Field(..., ge=1)


class DeliveryTripRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    code: str
    status: str
    vehicle_asset_id: int
    driver_user_id: int
    planned_date: date
    departed_at: datetime | None
    completed_at: datetime | None
    created_by: int
    note: str | None
    created_at: datetime
    updated_at: datetime


class DeliveryTripDetailRead(DeliveryTripRead):
    shipments: list[ShipmentRead] = Field(default_factory=list)


class ShipmentEventCreate(BaseModel):
    event_type: ShipmentEventType
    location_text: str | None = None
    description: str | None = None
    occurred_at: datetime | None = None
    source: ShipmentEventSource = "MANUAL"


class ShipmentEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    shipment_id: int
    event_type: str
    location_text: str | None
    description: str | None
    occurred_at: datetime
    source: str
    recorded_by: int | None
    created_at: datetime


class ReturnFailedShipmentRequest(BaseModel):
    return_location_id: int
    note: str | None = None
