from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.auth.models import UserWarehouseRole
from app.modules.maintenance.models import Asset
from app.modules.outbound.models import DeliveryTrip, Shipment, ShipmentEvent
from app.modules.outbound.schemas import (
    DeliveryTripAttachShipmentRequest,
    DeliveryTripCreate,
    DeliveryTripDetailRead,
    DeliveryTripRead,
    DeliveryTripUpdate,
    ShipmentRead,
)
from app.modules.warehouses.service import next_doc_code
from app.security.rbac import WarehouseRole


async def _get_trip(
    db: AsyncSession, warehouse_id: int, trip_id: int, *, lock: bool = False
) -> DeliveryTrip:
    stmt = select(DeliveryTrip).where(
        DeliveryTrip.warehouse_id == warehouse_id,
        DeliveryTrip.id == trip_id,
    )
    if lock:
        stmt = stmt.with_for_update()
    trip = (await db.execute(stmt)).scalar_one_or_none()
    if trip is None:
        raise NotFoundError(f"Delivery trip {trip_id} not found")
    return trip


async def _validate_vehicle_and_driver(
    db: AsyncSession, warehouse_id: int, vehicle_asset_id: int, driver_user_id: int
) -> None:
    asset = (
        await db.execute(
            select(Asset).where(Asset.warehouse_id == warehouse_id, Asset.id == vehicle_asset_id)
        )
    ).scalar_one_or_none()
    if asset is None:
        raise NotFoundError(f"Vehicle asset {vehicle_asset_id} not found")
    if asset.asset_type != "VEHICLE":
        raise BadRequestError("Asset must have asset_type='VEHICLE'")
    if asset.status != "AVAILABLE":
        raise ConflictError(f"Vehicle asset {asset.code} is not AVAILABLE (status={asset.status})")

    driver_role = (
        await db.execute(
            select(UserWarehouseRole).where(
                UserWarehouseRole.user_id == driver_user_id,
                UserWarehouseRole.warehouse_id == warehouse_id,
                UserWarehouseRole.role == WarehouseRole.DRIVER.value,
            )
        )
    ).scalar_one_or_none()
    if driver_role is None:
        raise BadRequestError(f"User {driver_user_id} does not hold DRIVER role in this warehouse")


async def list_delivery_trips(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    status: str | None = None,
    driver_user_id: int | None = None,
    vehicle_asset_id: int | None = None,
    planned_date: date | None = None,
) -> Page[DeliveryTripRead]:
    stmt = select(DeliveryTrip).where(DeliveryTrip.warehouse_id == warehouse_id)
    if status is not None:
        stmt = stmt.where(DeliveryTrip.status == status)
    if driver_user_id is not None:
        stmt = stmt.where(DeliveryTrip.driver_user_id == driver_user_id)
    if vehicle_asset_id is not None:
        stmt = stmt.where(DeliveryTrip.vehicle_asset_id == vehicle_asset_id)
    if planned_date is not None:
        stmt = stmt.where(DeliveryTrip.planned_date == planned_date)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(DeliveryTrip.planned_date.desc(), DeliveryTrip.id.desc())
                .offset(params.offset)
                .limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([DeliveryTripRead.model_validate(r) for r in rows], total, params)


async def get_delivery_trip_detail(
    db: AsyncSession, warehouse_id: int, trip_id: int
) -> DeliveryTripDetailRead:
    trip = await _get_trip(db, warehouse_id, trip_id)
    shipments = (
        (
            await db.execute(
                select(Shipment)
                .where(Shipment.delivery_trip_id == trip.id)
                .order_by(Shipment.stop_sequence.asc().nulls_last(), Shipment.id.asc())
            )
        )
        .scalars()
        .all()
    )
    base = DeliveryTripRead.model_validate(trip)
    return DeliveryTripDetailRead(
        **base.model_dump(),
        shipments=[ShipmentRead.model_validate(s) for s in shipments],
    )


async def create_delivery_trip(
    db: AsyncSession, warehouse_id: int, data: DeliveryTripCreate, actor_id: int
) -> DeliveryTripDetailRead:
    await _validate_vehicle_and_driver(db, warehouse_id, data.vehicle_asset_id, data.driver_user_id)
    code = await next_doc_code(db, warehouse_id, "TRP")
    trip = DeliveryTrip(
        warehouse_id=warehouse_id,
        code=code,
        status="PLANNED",
        vehicle_asset_id=data.vehicle_asset_id,
        driver_user_id=data.driver_user_id,
        planned_date=data.planned_date,
        created_by=actor_id,
        note=data.note,
    )
    db.add(trip)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="delivery_trip",
        entity_id=trip.id,
        action="CREATE",
        warehouse_id=warehouse_id,
        to_status="PLANNED",
    )
    return await get_delivery_trip_detail(db, warehouse_id, trip.id)


async def update_delivery_trip(
    db: AsyncSession, warehouse_id: int, trip_id: int, data: DeliveryTripUpdate, actor_id: int
) -> DeliveryTripDetailRead:
    trip = await _get_trip(db, warehouse_id, trip_id, lock=True)
    if trip.status != "PLANNED":
        raise ConflictError("Only PLANNED delivery trips can be updated")

    new_veh = data.vehicle_asset_id if data.vehicle_asset_id is not None else trip.vehicle_asset_id
    new_drv = data.driver_user_id if data.driver_user_id is not None else trip.driver_user_id
    if data.vehicle_asset_id is not None or data.driver_user_id is not None:
        await _validate_vehicle_and_driver(db, warehouse_id, new_veh, new_drv)

    trip.vehicle_asset_id = new_veh
    trip.driver_user_id = new_drv
    if data.planned_date is not None:
        trip.planned_date = data.planned_date
    if data.note is not None:
        trip.note = data.note
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="delivery_trip",
        entity_id=trip.id,
        action="UPDATE",
        warehouse_id=warehouse_id,
    )
    return await get_delivery_trip_detail(db, warehouse_id, trip.id)


async def attach_shipment_to_trip(
    db: AsyncSession,
    warehouse_id: int,
    trip_id: int,
    data: DeliveryTripAttachShipmentRequest,
    actor_id: int,
) -> DeliveryTripDetailRead:
    trip = await _get_trip(db, warehouse_id, trip_id, lock=True)
    if trip.status not in ("PLANNED", "LOADING"):
        raise ConflictError(f"Cannot attach shipments to trip in status {trip.status}")

    shp = (
        await db.execute(
            select(Shipment)
            .where(Shipment.warehouse_id == warehouse_id, Shipment.id == data.shipment_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if shp is None:
        raise NotFoundError(f"Shipment {data.shipment_id} not found")
    if shp.status not in ("PACKING", "PACKED", "FAILED"):
        raise ConflictError(f"Cannot attach shipment in status {shp.status}")
    if shp.carrier_id is not None:
        raise ConflictError("Shipment already has a carrier assigned (carrier XOR trip)")

    shp.delivery_trip_id = trip.id
    shp.stop_sequence = data.stop_sequence
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="delivery_trip",
        entity_id=trip.id,
        action="ATTACH_SHIPMENT",
        warehouse_id=warehouse_id,
        details={"shipment_id": shp.id, "stop_sequence": data.stop_sequence},
    )
    return await get_delivery_trip_detail(db, warehouse_id, trip.id)


async def detach_shipment_from_trip(
    db: AsyncSession, warehouse_id: int, trip_id: int, shipment_id: int, actor_id: int
) -> DeliveryTripDetailRead:
    trip = await _get_trip(db, warehouse_id, trip_id, lock=True)
    if trip.status not in ("PLANNED", "LOADING"):
        raise ConflictError(f"Cannot detach shipments from trip in status {trip.status}")

    shp = (
        await db.execute(
            select(Shipment)
            .where(
                Shipment.warehouse_id == warehouse_id,
                Shipment.id == shipment_id,
                Shipment.delivery_trip_id == trip.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if shp is None:
        raise NotFoundError(f"Shipment {shipment_id} is not attached to trip {trip.code}")
    if shp.status in ("SHIPPED", "DELIVERED", "RETURNED"):
        raise ConflictError(f"Cannot detach shipment in status {shp.status}")

    shp.delivery_trip_id = None
    shp.stop_sequence = None
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="delivery_trip",
        entity_id=trip.id,
        action="DETACH_SHIPMENT",
        warehouse_id=warehouse_id,
        details={"shipment_id": shp.id},
    )
    return await get_delivery_trip_detail(db, warehouse_id, trip.id)


async def start_trip_loading(
    db: AsyncSession, warehouse_id: int, trip_id: int, actor_id: int
) -> DeliveryTripDetailRead:
    trip = await _get_trip(db, warehouse_id, trip_id, lock=True)
    if trip.status != "PLANNED":
        raise ConflictError(f"Cannot start loading trip in status {trip.status}")

    cnt = (
        await db.execute(
            select(func.count()).select_from(Shipment).where(Shipment.delivery_trip_id == trip.id)
        )
    ).scalar_one()
    if int(cnt) == 0:
        raise BadRequestError("Trip must have at least one shipment before loading")

    trip.status = "LOADING"
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="delivery_trip",
        entity_id=trip.id,
        action="START_LOADING",
        warehouse_id=warehouse_id,
        from_status="PLANNED",
        to_status="LOADING",
    )
    return await get_delivery_trip_detail(db, warehouse_id, trip.id)


async def depart_delivery_trip(
    db: AsyncSession, warehouse_id: int, trip_id: int, actor_id: int
) -> DeliveryTripDetailRead:
    trip = await _get_trip(db, warehouse_id, trip_id, lock=True)
    if trip.status != "LOADING":
        raise ConflictError(f"Cannot depart trip in status {trip.status}")

    shipments = list(
        (
            await db.execute(
                select(Shipment).where(Shipment.delivery_trip_id == trip.id).with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not shipments:
        raise BadRequestError("Trip has no shipments")
    unshipped = [s.code for s in shipments if s.status != "SHIPPED"]
    if unshipped:
        raise ConflictError(f"All shipments must be SHIPPED before departure: {unshipped}")

    now = datetime.now(UTC)
    trip.status = "IN_TRANSIT"
    trip.departed_at = now
    for s in shipments:
        db.add(
            ShipmentEvent(
                warehouse_id=warehouse_id,
                shipment_id=s.id,
                event_type="OUT_FOR_DELIVERY",
                description=f"Departed on delivery trip {trip.code}",
                occurred_at=now,
                source="MANUAL",
                recorded_by=actor_id,
            )
        )

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="delivery_trip",
        entity_id=trip.id,
        action="DEPART",
        warehouse_id=warehouse_id,
        from_status="LOADING",
        to_status="IN_TRANSIT",
    )
    return await get_delivery_trip_detail(db, warehouse_id, trip.id)


async def complete_delivery_trip(
    db: AsyncSession, warehouse_id: int, trip_id: int, actor_id: int
) -> DeliveryTripDetailRead:
    trip = await _get_trip(db, warehouse_id, trip_id, lock=True)
    if trip.status != "IN_TRANSIT":
        raise ConflictError(f"Cannot complete trip in status {trip.status}")

    shipments = list(
        (await db.execute(select(Shipment).where(Shipment.delivery_trip_id == trip.id)))
        .scalars()
        .all()
    )
    non_terminal = [
        s.code
        for s in shipments
        if s.status not in ("DELIVERED", "FAILED", "RETURNED", "CANCELLED")
    ]
    if non_terminal:
        raise ConflictError(f"Shipments not yet terminal: {non_terminal}")

    trip.status = "COMPLETED"
    trip.completed_at = datetime.now(UTC)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="delivery_trip",
        entity_id=trip.id,
        action="COMPLETE",
        warehouse_id=warehouse_id,
        from_status="IN_TRANSIT",
        to_status="COMPLETED",
    )
    return await get_delivery_trip_detail(db, warehouse_id, trip.id)


async def cancel_delivery_trip(
    db: AsyncSession, warehouse_id: int, trip_id: int, actor_id: int
) -> DeliveryTripDetailRead:
    trip = await _get_trip(db, warehouse_id, trip_id, lock=True)
    if trip.status not in ("PLANNED", "LOADING"):
        raise ConflictError(f"Cannot cancel trip in status {trip.status}")

    prev = trip.status
    shipments = list(
        (
            await db.execute(
                select(Shipment).where(Shipment.delivery_trip_id == trip.id).with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for s in shipments:
        if s.status in ("SHIPPED", "DELIVERED", "RETURNED"):
            raise ConflictError(f"Cannot cancel trip with already dispatched shipment {s.code}")
        s.delivery_trip_id = None
        s.stop_sequence = None

    trip.status = "CANCELLED"
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="delivery_trip",
        entity_id=trip.id,
        action="CANCEL",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="CANCELLED",
    )
    return await get_delivery_trip_detail(db, warehouse_id, trip.id)
