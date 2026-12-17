from datetime import date

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_warehouse_permission
from app.core.database import get_db, run_with_retry
from app.core.pagination import Page, PageParams
from app.modules.outbound.schemas import (
    AssignCarrierRequest,
    CancelSalesOrderRequest,
    DeliverShipmentRequest,
    DeliveryTripAttachShipmentRequest,
    DeliveryTripCreate,
    DeliveryTripDetailRead,
    DeliveryTripRead,
    DeliveryTripUpdate,
    FailShipmentRequest,
    PackageCreate,
    PackageItemCreate,
    PackageItemRead,
    PackageRead,
    RedispatchShipmentRequest,
    ReturnFailedShipmentRequest,
    SalesOrderCreate,
    SalesOrderDetailRead,
    SalesOrderRead,
    SalesOrderUpdate,
    ShipmentCreate,
    ShipmentDetailRead,
    ShipmentEventCreate,
    ShipmentEventRead,
    ShipmentRead,
)
from app.modules.outbound.services import (
    add_package_item,
    allocate_sales_order,
    assign_carrier,
    attach_shipment_to_trip,
    cancel_delivery_trip,
    cancel_sales_order,
    cancel_shipment,
    complete_delivery_trip,
    confirm_sales_order,
    create_delivery_trip,
    create_package,
    create_sales_order,
    create_shipment,
    delete_sales_order,
    depart_delivery_trip,
    detach_shipment_from_trip,
    dispatch_shipment,
    get_delivery_trip_detail,
    get_sales_order_detail,
    get_shipment_detail,
    list_delivery_trips,
    list_sales_orders,
    list_shipment_events,
    list_shipments,
    mark_shipment_delivered,
    mark_shipment_failed,
    mark_shipment_packed,
    record_shipment_event,
    redispatch_shipment,
    release_partial_sales_order,
    remove_package_item,
    return_failed_shipment,
    start_trip_loading,
    update_delivery_trip,
    update_sales_order,
)
from app.security.rbac import Permission, Principal

router = APIRouter(prefix="/warehouses/{warehouse_id}", tags=["outbound"])


@router.get("/sales-orders", response_model=Page[SalesOrderRead])
async def list_sales_orders_endpoint(
    warehouse_id: int,
    so_status: str | None = Query(None, alias="status"),
    customer_id: int | None = Query(None),
    priority: int | None = Query(None),
    search: str | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.OUTBOUND_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[SalesOrderRead]:
    return await list_sales_orders(
        db,
        warehouse_id,
        params,
        status=so_status,
        customer_id=customer_id,
        priority=priority,
        search=search,
    )


@router.post(
    "/sales-orders",
    response_model=SalesOrderDetailRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_sales_order_endpoint(
    warehouse_id: int,
    body: SalesOrderCreate,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_WRITE),
    db: AsyncSession = Depends(get_db),
) -> SalesOrderDetailRead:
    return await create_sales_order(db, warehouse_id, body, principal.id)


@router.get("/sales-orders/{so_id}", response_model=SalesOrderDetailRead)
async def get_sales_order_endpoint(
    warehouse_id: int,
    so_id: int,
    _principal: Principal = require_warehouse_permission(Permission.OUTBOUND_READ),
    db: AsyncSession = Depends(get_db),
) -> SalesOrderDetailRead:
    return await get_sales_order_detail(db, warehouse_id, so_id)


@router.patch("/sales-orders/{so_id}", response_model=SalesOrderDetailRead)
async def update_sales_order_endpoint(
    warehouse_id: int,
    so_id: int,
    body: SalesOrderUpdate,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_WRITE),
    db: AsyncSession = Depends(get_db),
) -> SalesOrderDetailRead:
    return await update_sales_order(db, warehouse_id, so_id, body, principal.id)


@router.delete("/sales-orders/{so_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_sales_order_endpoint(
    warehouse_id: int,
    so_id: int,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_WRITE),
    db: AsyncSession = Depends(get_db),
) -> None:
    await delete_sales_order(db, warehouse_id, so_id, principal.id)


@router.post("/sales-orders/{so_id}/confirm", response_model=SalesOrderDetailRead)
async def confirm_sales_order_endpoint(
    warehouse_id: int,
    so_id: int,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_WRITE),
    db: AsyncSession = Depends(get_db),
) -> SalesOrderDetailRead:
    return await run_with_retry(
        db,
        lambda: confirm_sales_order(db, warehouse_id, so_id, principal.id),
    )


@router.post("/sales-orders/{so_id}/allocate", response_model=SalesOrderDetailRead)
async def allocate_sales_order_endpoint(
    warehouse_id: int,
    so_id: int,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_WRITE),
    db: AsyncSession = Depends(get_db),
) -> SalesOrderDetailRead:
    return await run_with_retry(
        db,
        lambda: allocate_sales_order(db, warehouse_id, so_id, principal.id),
    )


@router.post("/sales-orders/{so_id}/release-partial", response_model=SalesOrderDetailRead)
async def release_partial_sales_order_endpoint(
    warehouse_id: int,
    so_id: int,
    principal: Principal = require_warehouse_permission(Permission.WAREHOUSE_WRITE),
    db: AsyncSession = Depends(get_db),
) -> SalesOrderDetailRead:
    return await release_partial_sales_order(db, warehouse_id, so_id, principal.id)


@router.post("/sales-orders/{so_id}/cancel", response_model=SalesOrderDetailRead)
async def cancel_sales_order_endpoint(
    warehouse_id: int,
    so_id: int,
    body: CancelSalesOrderRequest,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_WRITE),
    db: AsyncSession = Depends(get_db),
) -> SalesOrderDetailRead:
    return await cancel_sales_order(
        db, warehouse_id, so_id, body.reason, body.putback_location_id, principal
    )


@router.get("/shipments", response_model=Page[ShipmentRead])
async def list_shipments_endpoint(
    warehouse_id: int,
    shp_status: str | None = Query(None, alias="status"),
    sales_order_id: int | None = Query(None),
    carrier_id: int | None = Query(None),
    tracking_number: str | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.OUTBOUND_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[ShipmentRead]:
    return await list_shipments(
        db,
        warehouse_id,
        params,
        status=shp_status,
        sales_order_id=sales_order_id,
        carrier_id=carrier_id,
        tracking_number=tracking_number,
    )


@router.post(
    "/shipments",
    response_model=ShipmentDetailRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_shipment_endpoint(
    warehouse_id: int,
    body: ShipmentCreate,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_PACK),
    db: AsyncSession = Depends(get_db),
) -> ShipmentDetailRead:
    return await create_shipment(db, warehouse_id, body, principal.id)


@router.get("/shipments/{shipment_id}", response_model=ShipmentDetailRead)
async def get_shipment_endpoint(
    warehouse_id: int,
    shipment_id: int,
    _principal: Principal = require_warehouse_permission(Permission.OUTBOUND_READ),
    db: AsyncSession = Depends(get_db),
) -> ShipmentDetailRead:
    return await get_shipment_detail(db, warehouse_id, shipment_id)


@router.post(
    "/shipments/{shipment_id}/packages",
    response_model=PackageRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_package_endpoint(
    warehouse_id: int,
    shipment_id: int,
    body: PackageCreate,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_PACK),
    db: AsyncSession = Depends(get_db),
) -> PackageRead:
    return await create_package(db, warehouse_id, shipment_id, body, principal.id)


@router.post(
    "/shipments/{shipment_id}/packages/{package_id}/items",
    response_model=PackageItemRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_package_item_endpoint(
    warehouse_id: int,
    shipment_id: int,
    package_id: int,
    body: PackageItemCreate,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_PACK),
    db: AsyncSession = Depends(get_db),
) -> PackageItemRead:
    return await add_package_item(db, warehouse_id, shipment_id, package_id, body, principal.id)


@router.delete(
    "/shipments/{shipment_id}/packages/{package_id}/items/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_package_item_endpoint(
    warehouse_id: int,
    shipment_id: int,
    package_id: int,
    item_id: int,
    _principal: Principal = require_warehouse_permission(Permission.OUTBOUND_PACK),
    db: AsyncSession = Depends(get_db),
) -> None:
    await remove_package_item(db, warehouse_id, shipment_id, package_id, item_id)


@router.post("/shipments/{shipment_id}/pack", response_model=ShipmentDetailRead)
async def mark_shipment_packed_endpoint(
    warehouse_id: int,
    shipment_id: int,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_PACK),
    db: AsyncSession = Depends(get_db),
) -> ShipmentDetailRead:
    return await mark_shipment_packed(db, warehouse_id, shipment_id, principal.id)


@router.patch("/shipments/{shipment_id}/carrier", response_model=ShipmentDetailRead)
async def assign_carrier_endpoint(
    warehouse_id: int,
    shipment_id: int,
    body: AssignCarrierRequest,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> ShipmentDetailRead:
    return await assign_carrier(db, warehouse_id, shipment_id, body, principal.id)


@router.post("/shipments/{shipment_id}/dispatch", response_model=ShipmentDetailRead)
async def dispatch_shipment_endpoint(
    warehouse_id: int,
    shipment_id: int,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_SHIP),
    db: AsyncSession = Depends(get_db),
) -> ShipmentDetailRead:
    return await run_with_retry(
        db,
        lambda: dispatch_shipment(db, warehouse_id, shipment_id, principal.id),
    )


@router.post("/shipments/{shipment_id}/deliver", response_model=ShipmentDetailRead)
async def deliver_shipment_endpoint(
    warehouse_id: int,
    shipment_id: int,
    body: DeliverShipmentRequest,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_SHIP),
    db: AsyncSession = Depends(get_db),
) -> ShipmentDetailRead:
    return await mark_shipment_delivered(db, warehouse_id, shipment_id, body, principal.id)


@router.post("/shipments/{shipment_id}/fail", response_model=ShipmentDetailRead)
async def fail_shipment_endpoint(
    warehouse_id: int,
    shipment_id: int,
    body: FailShipmentRequest,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_SHIP),
    db: AsyncSession = Depends(get_db),
) -> ShipmentDetailRead:
    return await mark_shipment_failed(
        db, warehouse_id, shipment_id, body.failure_reason, principal.id
    )


@router.post("/shipments/{shipment_id}/redispatch", response_model=ShipmentDetailRead)
async def redispatch_shipment_endpoint(
    warehouse_id: int,
    shipment_id: int,
    body: RedispatchShipmentRequest,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> ShipmentDetailRead:
    return await redispatch_shipment(db, warehouse_id, shipment_id, body, principal.id)


@router.post("/shipments/{shipment_id}/cancel", response_model=ShipmentDetailRead)
async def cancel_shipment_endpoint(
    warehouse_id: int,
    shipment_id: int,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> ShipmentDetailRead:
    return await cancel_shipment(db, warehouse_id, shipment_id, principal.id)


@router.get("/shipments/{shipment_id}/events", response_model=list[ShipmentEventRead])
async def list_shipment_events_endpoint(
    warehouse_id: int,
    shipment_id: int,
    _principal: Principal = require_warehouse_permission(Permission.OUTBOUND_READ),
    db: AsyncSession = Depends(get_db),
) -> list[ShipmentEventRead]:
    return await list_shipment_events(db, warehouse_id, shipment_id)


@router.post(
    "/shipments/{shipment_id}/events",
    response_model=ShipmentEventRead,
    status_code=status.HTTP_201_CREATED,
)
async def record_shipment_event_endpoint(
    warehouse_id: int,
    shipment_id: int,
    body: ShipmentEventCreate,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_SHIP),
    db: AsyncSession = Depends(get_db),
) -> ShipmentEventRead:
    return await record_shipment_event(db, warehouse_id, shipment_id, body, principal.id)


@router.post("/shipments/{shipment_id}/return", response_model=ShipmentDetailRead)
async def return_failed_shipment_endpoint(
    warehouse_id: int,
    shipment_id: int,
    body: ReturnFailedShipmentRequest,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> ShipmentDetailRead:
    return await return_failed_shipment(db, warehouse_id, shipment_id, body, principal.id)


# --- Delivery Trips (Phase 2) ---


@router.get("/delivery-trips", response_model=Page[DeliveryTripRead])
async def list_delivery_trips_endpoint(
    warehouse_id: int,
    trip_status: str | None = Query(None, alias="status"),
    driver_user_id: int | None = Query(None),
    vehicle_asset_id: int | None = Query(None),
    planned_date: date | None = Query(None),
    my_trips: bool = Query(False),
    params: PageParams = Depends(),
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[DeliveryTripRead]:
    drv = principal.id if my_trips else driver_user_id
    return await list_delivery_trips(
        db,
        warehouse_id,
        params,
        status=trip_status,
        driver_user_id=drv,
        vehicle_asset_id=vehicle_asset_id,
        planned_date=planned_date,
    )


@router.post(
    "/delivery-trips",
    response_model=DeliveryTripDetailRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_delivery_trip_endpoint(
    warehouse_id: int,
    body: DeliveryTripCreate,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> DeliveryTripDetailRead:
    return await create_delivery_trip(db, warehouse_id, body, principal.id)


@router.get("/delivery-trips/{trip_id}", response_model=DeliveryTripDetailRead)
async def get_delivery_trip_endpoint(
    warehouse_id: int,
    trip_id: int,
    _principal: Principal = require_warehouse_permission(Permission.OUTBOUND_READ),
    db: AsyncSession = Depends(get_db),
) -> DeliveryTripDetailRead:
    return await get_delivery_trip_detail(db, warehouse_id, trip_id)


@router.patch("/delivery-trips/{trip_id}", response_model=DeliveryTripDetailRead)
async def update_delivery_trip_endpoint(
    warehouse_id: int,
    trip_id: int,
    body: DeliveryTripUpdate,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> DeliveryTripDetailRead:
    return await update_delivery_trip(db, warehouse_id, trip_id, body, principal.id)


@router.post("/delivery-trips/{trip_id}/shipments", response_model=DeliveryTripDetailRead)
async def attach_shipment_to_trip_endpoint(
    warehouse_id: int,
    trip_id: int,
    body: DeliveryTripAttachShipmentRequest,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> DeliveryTripDetailRead:
    return await attach_shipment_to_trip(db, warehouse_id, trip_id, body, principal.id)


@router.delete(
    "/delivery-trips/{trip_id}/shipments/{shipment_id}",
    response_model=DeliveryTripDetailRead,
)
async def detach_shipment_from_trip_endpoint(
    warehouse_id: int,
    trip_id: int,
    shipment_id: int,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> DeliveryTripDetailRead:
    return await detach_shipment_from_trip(db, warehouse_id, trip_id, shipment_id, principal.id)


@router.post("/delivery-trips/{trip_id}/start-loading", response_model=DeliveryTripDetailRead)
async def start_trip_loading_endpoint(
    warehouse_id: int,
    trip_id: int,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_SHIP),
    db: AsyncSession = Depends(get_db),
) -> DeliveryTripDetailRead:
    return await start_trip_loading(db, warehouse_id, trip_id, principal.id)


@router.post("/delivery-trips/{trip_id}/depart", response_model=DeliveryTripDetailRead)
async def depart_delivery_trip_endpoint(
    warehouse_id: int,
    trip_id: int,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_SHIP),
    db: AsyncSession = Depends(get_db),
) -> DeliveryTripDetailRead:
    return await depart_delivery_trip(db, warehouse_id, trip_id, principal.id)


@router.post("/delivery-trips/{trip_id}/complete", response_model=DeliveryTripDetailRead)
async def complete_delivery_trip_endpoint(
    warehouse_id: int,
    trip_id: int,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_SHIP),
    db: AsyncSession = Depends(get_db),
) -> DeliveryTripDetailRead:
    return await complete_delivery_trip(db, warehouse_id, trip_id, principal.id)


@router.post("/delivery-trips/{trip_id}/cancel", response_model=DeliveryTripDetailRead)
async def cancel_delivery_trip_endpoint(
    warehouse_id: int,
    trip_id: int,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> DeliveryTripDetailRead:
    return await cancel_delivery_trip(db, warehouse_id, trip_id, principal.id)
