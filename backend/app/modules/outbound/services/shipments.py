from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.inventory.models import StockBalance
from app.modules.inventory.services import (
    LedgerEntryInput,
    ensure_balance,
    post_ledger_entries,
)
from app.modules.locations.service import get_location
from app.modules.outbound.models import (
    DeliveryTrip,
    Package,
    PackageItem,
    SalesOrderLine,
    Shipment,
    ShipmentEvent,
)
from app.modules.outbound.schemas import (
    AssignCarrierRequest,
    DeliverShipmentRequest,
    PackageCreate,
    PackageDetailRead,
    PackageItemCreate,
    PackageItemRead,
    PackageRead,
    RedispatchShipmentRequest,
    ReturnFailedShipmentRequest,
    ShipmentCreate,
    ShipmentDetailRead,
    ShipmentEventCreate,
    ShipmentEventRead,
    ShipmentRead,
)
from app.modules.outbound.services.sales_orders import get_so, get_so_lines
from app.modules.partners.service import get_partner
from app.modules.returns.models import ReturnOrder, ReturnOrderLine
from app.modules.warehouses.service import next_doc_code
from app.modules.work.models import WorkOrder
from app.modules.work.services import create_exception_record, create_work_order


async def _get_shipment(
    db: AsyncSession, warehouse_id: int, shipment_id: int, *, lock: bool = False
) -> Shipment:
    stmt = select(Shipment).where(Shipment.warehouse_id == warehouse_id, Shipment.id == shipment_id)
    if lock:
        stmt = stmt.with_for_update()
    shp = (await db.execute(stmt)).scalar_one_or_none()
    if shp is None:
        raise NotFoundError(f"Shipment {shipment_id} not found")
    return shp


async def list_shipments(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    status: str | None = None,
    sales_order_id: int | None = None,
    carrier_id: int | None = None,
    tracking_number: str | None = None,
) -> Page[ShipmentRead]:
    stmt = select(Shipment).where(Shipment.warehouse_id == warehouse_id)
    if status is not None:
        stmt = stmt.where(Shipment.status == status)
    if sales_order_id is not None:
        stmt = stmt.where(Shipment.sales_order_id == sales_order_id)
    if carrier_id is not None:
        stmt = stmt.where(Shipment.carrier_id == carrier_id)
    if tracking_number is not None:
        stmt = stmt.where(Shipment.tracking_number == tracking_number)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(Shipment.id.desc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([ShipmentRead.model_validate(r) for r in rows], total, params)


async def get_shipment_detail(
    db: AsyncSession, warehouse_id: int, shipment_id: int
) -> ShipmentDetailRead:
    shp = await _get_shipment(db, warehouse_id, shipment_id)
    pkgs = (
        (
            await db.execute(
                select(Package).where(Package.shipment_id == shp.id).order_by(Package.id.asc())
            )
        )
        .scalars()
        .all()
    )
    pkg_details: list[PackageDetailRead] = []
    for p in pkgs:
        items = (
            (
                await db.execute(
                    select(PackageItem)
                    .where(PackageItem.package_id == p.id)
                    .order_by(PackageItem.id.asc())
                )
            )
            .scalars()
            .all()
        )
        base_pkg = PackageRead.model_validate(p)
        pkg_details.append(
            PackageDetailRead(
                **base_pkg.model_dump(),
                items=[PackageItemRead.model_validate(i) for i in items],
            )
        )
    base_shp = ShipmentRead.model_validate(shp)
    return ShipmentDetailRead(**base_shp.model_dump(), packages=pkg_details)


async def create_shipment(
    db: AsyncSession, warehouse_id: int, data: ShipmentCreate, actor_id: int
) -> ShipmentDetailRead:
    so = await get_so(db, warehouse_id, data.sales_order_id, lock=True)
    if so.status not in ("PICKED", "PARTIALLY_SHIPPED"):
        raise ConflictError(f"Cannot create shipment for SO in status {so.status}")

    loc = await get_location(db, warehouse_id, data.staging_location_id)
    if loc.location_type != "STAGING" or not loc.is_active:
        raise BadRequestError("staging_location_id must be an active STAGING location")

    carrier_id = data.carrier_id or so.carrier_id
    if carrier_id is not None:
        carrier = await get_partner(db, carrier_id)
        if not carrier.is_carrier or not carrier.is_active:
            raise BadRequestError("Carrier is not an active carrier")

    code = await next_doc_code(db, warehouse_id, "SHP")
    shp = Shipment(
        warehouse_id=warehouse_id,
        sales_order_id=so.id,
        code=code,
        status="PACKING",
        staging_location_id=loc.id,
        carrier_id=carrier_id,
        note=data.note,
        created_by=actor_id,
    )
    db.add(shp)
    await db.flush()

    existing_pack_wo = (
        await db.execute(
            select(WorkOrder).where(
                WorkOrder.warehouse_id == warehouse_id,
                WorkOrder.sales_order_id == so.id,
                WorkOrder.work_type == "PACK",
                WorkOrder.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS")),
            )
        )
    ).scalar_one_or_none()
    if existing_pack_wo is None:
        await create_work_order(
            db,
            warehouse_id=warehouse_id,
            work_type="PACK",
            created_by=actor_id,
            priority=so.priority,
            sales_order_id=so.id,
            assigned_to=actor_id,
            auto_start=True,
        )

    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="shipment",
        entity_id=shp.id,
        action="CREATE",
        warehouse_id=warehouse_id,
        to_status="PACKING",
    )
    return await get_shipment_detail(db, warehouse_id, shp.id)


async def create_package(
    db: AsyncSession,
    warehouse_id: int,
    shipment_id: int,
    data: PackageCreate,
    actor_id: int,
) -> PackageRead:
    shp = await _get_shipment(db, warehouse_id, shipment_id, lock=True)
    if shp.status != "PACKING":
        raise ConflictError("Packages can only be created while shipment is PACKING")

    if data.parent_package_id is not None:
        if data.package_type == "PALLET":
            raise BadRequestError("A PALLET cannot have a parent_package_id")
        parent = await db.get(Package, data.parent_package_id)
        if parent is None or parent.shipment_id != shp.id:
            raise NotFoundError("Parent package not found in this shipment")

    pkg_code = (
        data.code or f"WH{warehouse_id}-{shp.code}-{await next_doc_code(db, warehouse_id, 'PKG')}"
    )
    dup = (
        await db.execute(select(Package.id).where(Package.code == pkg_code))
    ).scalar_one_or_none()
    if dup is not None:
        raise ConflictError(f"Package code '{pkg_code}' already exists")

    pkg = Package(
        warehouse_id=warehouse_id,
        shipment_id=shp.id,
        code=pkg_code,
        package_type=data.package_type,
        parent_package_id=data.parent_package_id,
        gross_weight_kg=data.gross_weight_kg,
        created_by=actor_id,
    )
    db.add(pkg)
    await db.flush()
    await db.refresh(pkg)
    return PackageRead.model_validate(pkg)


async def add_package_item(
    db: AsyncSession,
    warehouse_id: int,
    shipment_id: int,
    package_id: int,
    data: PackageItemCreate,
    actor_id: int,
) -> PackageItemRead:
    shp = await _get_shipment(db, warehouse_id, shipment_id, lock=True)
    if shp.status != "PACKING":
        raise ConflictError("Items can only be packed while shipment is PACKING")

    pkg = await db.get(Package, package_id)
    if pkg is None or pkg.shipment_id != shp.id:
        raise NotFoundError(f"Package {package_id} not found in shipment {shp.code}")

    so_line = (
        await db.execute(
            select(SalesOrderLine)
            .where(
                SalesOrderLine.id == data.sales_order_line_id,
                SalesOrderLine.sales_order_id == shp.sales_order_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if so_line is None:
        raise NotFoundError("Sales order line does not belong to this shipment's sales order")

    already_packed = (
        await db.execute(
            select(func.coalesce(func.sum(PackageItem.qty), 0))
            .join(Package, Package.id == PackageItem.package_id)
            .join(Shipment, Shipment.id == Package.shipment_id)
            .where(
                PackageItem.sales_order_line_id == so_line.id,
                Shipment.status != "CANCELLED",
            )
        )
    ).scalar_one()

    if Decimal(already_packed) + data.qty > so_line.picked_qty:
        raise ConflictError(
            f"Cannot pack {data.qty}: total packed would exceed picked_qty ({so_line.picked_qty})"
        )

    existing_item = (
        await db.execute(
            select(PackageItem).where(
                PackageItem.package_id == pkg.id,
                PackageItem.sales_order_line_id == so_line.id,
                PackageItem.lot_id.is_not_distinct_from(data.lot_id),
            )
        )
    ).scalar_one_or_none()

    if existing_item is None:
        item = PackageItem(
            warehouse_id=warehouse_id,
            package_id=pkg.id,
            sales_order_line_id=so_line.id,
            product_id=so_line.product_id,
            lot_id=data.lot_id,
            qty=data.qty,
            packed_by=actor_id,
        )
        db.add(item)
    else:
        existing_item.qty += data.qty
        item = existing_item

    await db.flush()
    await db.refresh(item)
    return PackageItemRead.model_validate(item)


async def remove_package_item(
    db: AsyncSession, warehouse_id: int, shipment_id: int, package_id: int, item_id: int
) -> None:
    shp = await _get_shipment(db, warehouse_id, shipment_id, lock=True)
    if shp.status != "PACKING":
        raise ConflictError("Can only remove items while shipment is PACKING")
    item = await db.get(PackageItem, item_id)
    if item is None or item.package_id != package_id:
        raise NotFoundError(f"Package item {item_id} not found")
    pkg = await db.get(Package, package_id)
    if pkg is None or pkg.shipment_id != shp.id:
        raise NotFoundError(f"Package {package_id} not found")
    await db.delete(item)


async def mark_shipment_packed(
    db: AsyncSession, warehouse_id: int, shipment_id: int, actor_id: int
) -> ShipmentDetailRead:
    shp = await _get_shipment(db, warehouse_id, shipment_id, lock=True)
    if shp.status != "PACKING":
        raise ConflictError(f"Cannot mark shipment PACKED from status {shp.status}")

    item_cnt = (
        await db.execute(
            select(func.count())
            .select_from(PackageItem)
            .join(Package, Package.id == PackageItem.package_id)
            .where(Package.shipment_id == shp.id)
        )
    ).scalar_one()
    if int(item_cnt) == 0:
        raise BadRequestError("Shipment must have at least one packed item")

    shp.status = "PACKED"
    now = datetime.now(UTC)

    pack_wos = (
        (
            await db.execute(
                select(WorkOrder)
                .where(
                    WorkOrder.warehouse_id == warehouse_id,
                    WorkOrder.sales_order_id == shp.sales_order_id,
                    WorkOrder.work_type == "PACK",
                    WorkOrder.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS")),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for wo in pack_wos:
        wo.completed_by = actor_id
        wo.completed_at = now
        if wo.started_at is None:
            wo.started_at = now
        if wo.assigned_to is None:
            wo.assigned_to = actor_id
            wo.assigned_by = actor_id
            wo.assigned_at = now
        wo.status = "COMPLETED"

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="shipment",
        entity_id=shp.id,
        action="PACK",
        warehouse_id=warehouse_id,
        from_status="PACKING",
        to_status="PACKED",
    )
    return await get_shipment_detail(db, warehouse_id, shp.id)


async def assign_carrier(
    db: AsyncSession,
    warehouse_id: int,
    shipment_id: int,
    data: AssignCarrierRequest,
    actor_id: int,
) -> ShipmentDetailRead:
    shp = await _get_shipment(db, warehouse_id, shipment_id, lock=True)
    if shp.status not in ("PACKING", "PACKED"):
        raise ConflictError(f"Cannot assign carrier in status {shp.status}")
    if shp.delivery_trip_id is not None:
        raise ConflictError("Shipment is assigned to a delivery trip (carrier XOR trip)")
    carrier = await get_partner(db, data.carrier_id)
    if not carrier.is_carrier or not carrier.is_active:
        raise BadRequestError("Partner is not an active carrier")

    shp.carrier_id = carrier.id
    shp.tracking_number = data.tracking_number
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="shipment",
        entity_id=shp.id,
        action="ASSIGN_CARRIER",
        warehouse_id=warehouse_id,
        details={"carrier_id": carrier.id, "tracking_number": data.tracking_number},
    )
    return await get_shipment_detail(db, warehouse_id, shp.id)


async def dispatch_shipment(
    db: AsyncSession, warehouse_id: int, shipment_id: int, actor_id: int
) -> ShipmentDetailRead:
    shp = await _get_shipment(db, warehouse_id, shipment_id, lock=True)
    if shp.status != "PACKED":
        raise ConflictError(f"Cannot dispatch shipment in status {shp.status}")
    if (shp.carrier_id is None) == (shp.delivery_trip_id is None):
        raise BadRequestError(
            "Exactly one of carrier or delivery_trip must be assigned before dispatch"
        )

    so = await get_so(db, warehouse_id, shp.sales_order_id, lock=True)
    items = (
        (
            await db.execute(
                select(PackageItem)
                .join(Package, Package.id == PackageItem.package_id)
                .where(Package.shipment_id == shp.id)
                .order_by(PackageItem.id.asc())
            )
        )
        .scalars()
        .all()
    )
    if not items:
        raise BadRequestError("Shipment has no packed items")

    req_by_key: dict[tuple[int, int | None], Decimal] = {}
    qty_by_so_line: dict[int, Decimal] = {}
    for item in items:
        key = (item.product_id, item.lot_id)
        req_by_key[key] = req_by_key.get(key, Decimal("0")) + item.qty
        qty_by_so_line[item.sales_order_line_id] = (
            qty_by_so_line.get(item.sales_order_line_id, Decimal("0")) + item.qty
        )

    bal_by_key: dict[tuple[int, int | None], StockBalance] = {}
    for prod_id, lot_id in req_by_key:
        bal = await ensure_balance(
            db, warehouse_id, shp.staging_location_id, prod_id, lot_id, "AVAILABLE"
        )
        bal_by_key[(prod_id, lot_id)] = bal

    bal_ids = sorted({b.id for b in bal_by_key.values()})
    locked_bals = (
        (
            await db.execute(
                select(StockBalance)
                .where(StockBalance.id.in_(bal_ids))
                .order_by(StockBalance.id.asc())
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    locked_map = {b.id: b for b in locked_bals}

    for (prod_id, lot_id), needed in req_by_key.items():
        b = locked_map[bal_by_key[(prod_id, lot_id)].id]
        if b.on_hand_qty - b.reserved_qty < needed:
            await create_exception_record(
                db,
                warehouse_id=warehouse_id,
                exception_type="MISSING_INVENTORY",
                description=(
                    f"Short staging stock dispatching {shp.code}: "
                    f"need {needed}, available {b.on_hand_qty - b.reserved_qty}"
                ),
                reported_by=actor_id,
                shipment_id=shp.id,
                product_id=prod_id,
                lot_id=lot_id,
                location_id=shp.staging_location_id,
                expected_qty=needed,
                actual_qty=b.on_hand_qty - b.reserved_qty,
            )
            raise ConflictError("Insufficient staging stock to dispatch shipment")

    entries = [
        LedgerEntryInput(
            balance_id=bal_by_key[key].id,
            warehouse_id=warehouse_id,
            location_id=shp.staging_location_id,
            product_id=key[0],
            lot_id=key[1],
            stock_status="AVAILABLE",
            qty_change=-needed,
            movement_type="SHIPMENT",
            source_type="SHIPMENT",
            source_id=shp.id,
            source_code=shp.code,
            performed_by=actor_id,
        )
        for key, needed in req_by_key.items()
    ]
    await post_ledger_entries(db, entries)

    so_lines = await get_so_lines(db, so.id, lock=True)
    for line in so_lines:
        if line.id in qty_by_so_line:
            line.shipped_qty += qty_by_so_line[line.id]

    if all(line.shipped_qty + line.cancelled_qty >= line.ordered_qty for line in so_lines):
        so.status = "SHIPPED"
    else:
        so.status = "PARTIALLY_SHIPPED"

    now = datetime.now(UTC)
    shp.status = "SHIPPED"
    shp.shipped_by = actor_id
    shp.shipped_at = now

    dispatch_wo = await create_work_order(
        db,
        warehouse_id=warehouse_id,
        work_type="DISPATCH",
        created_by=actor_id,
        priority=so.priority,
        shipment_id=shp.id,
        assigned_to=actor_id,
        auto_start=True,
    )
    dispatch_wo.completed_by = actor_id
    dispatch_wo.completed_at = now
    dispatch_wo.status = "COMPLETED"

    db.add(
        ShipmentEvent(
            warehouse_id=warehouse_id,
            shipment_id=shp.id,
            event_type="PICKED_UP",
            description=f"Shipment {shp.code} dispatched",
            occurred_at=now,
            source="MANUAL",
            recorded_by=actor_id,
        )
    )

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="shipment",
        entity_id=shp.id,
        action="DISPATCH",
        warehouse_id=warehouse_id,
        from_status="PACKED",
        to_status="SHIPPED",
    )
    return await get_shipment_detail(db, warehouse_id, shp.id)


async def mark_shipment_delivered(
    db: AsyncSession,
    warehouse_id: int,
    shipment_id: int,
    data: DeliverShipmentRequest,
    actor_id: int,
) -> ShipmentDetailRead:
    shp = await _get_shipment(db, warehouse_id, shipment_id, lock=True)
    if shp.status != "SHIPPED":
        raise ConflictError(f"Cannot mark shipment DELIVERED from status {shp.status}")

    now = datetime.now(UTC)
    shp.status = "DELIVERED"
    shp.delivered_at = now
    shp.delivered_to_name = data.delivered_to_name
    shp.pod_ref = data.pod_ref
    db.add(
        ShipmentEvent(
            warehouse_id=warehouse_id,
            shipment_id=shp.id,
            event_type="DELIVERED",
            description=f"Delivered to {data.delivered_to_name or 'recipient'}",
            occurred_at=now,
            source="MANUAL",
            recorded_by=actor_id,
        )
    )
    await db.flush()

    so = await get_so(db, warehouse_id, shp.sales_order_id, lock=True)
    undelivered = (
        await db.execute(
            select(func.count())
            .select_from(Shipment)
            .where(
                Shipment.sales_order_id == so.id,
                Shipment.status.notin_(("DELIVERED", "CANCELLED")),
            )
        )
    ).scalar_one()
    if int(undelivered) == 0 and so.status == "SHIPPED":
        so.status = "DELIVERED"

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="shipment",
        entity_id=shp.id,
        action="DELIVER",
        warehouse_id=warehouse_id,
        from_status="SHIPPED",
        to_status="DELIVERED",
    )
    return await get_shipment_detail(db, warehouse_id, shp.id)


async def mark_shipment_failed(
    db: AsyncSession,
    warehouse_id: int,
    shipment_id: int,
    failure_reason: str,
    actor_id: int,
) -> ShipmentDetailRead:
    shp = await _get_shipment(db, warehouse_id, shipment_id, lock=True)
    if shp.status != "SHIPPED":
        raise ConflictError(f"Cannot mark shipment FAILED from status {shp.status}")

    now = datetime.now(UTC)
    shp.status = "FAILED"
    shp.failure_reason = failure_reason.strip()
    db.add(
        ShipmentEvent(
            warehouse_id=warehouse_id,
            shipment_id=shp.id,
            event_type="DELIVERY_ATTEMPT_FAILED",
            description=shp.failure_reason,
            occurred_at=now,
            source="MANUAL",
            recorded_by=actor_id,
        )
    )
    await create_exception_record(
        db,
        warehouse_id=warehouse_id,
        exception_type="DELIVERY_FAILED",
        description=f"Delivery failed for {shp.code}: {shp.failure_reason}",
        reported_by=actor_id,
        shipment_id=shp.id,
    )
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="shipment",
        entity_id=shp.id,
        action="DELIVERY_FAILED",
        warehouse_id=warehouse_id,
        from_status="SHIPPED",
        to_status="FAILED",
        details={"failure_reason": shp.failure_reason},
    )
    return await get_shipment_detail(db, warehouse_id, shp.id)


async def redispatch_shipment(
    db: AsyncSession,
    warehouse_id: int,
    shipment_id: int,
    data: RedispatchShipmentRequest,
    actor_id: int,
) -> ShipmentDetailRead:
    shp = await _get_shipment(db, warehouse_id, shipment_id, lock=True)
    if shp.status != "FAILED":
        raise ConflictError("Only FAILED shipments can be redispatched")
    if (data.carrier_id is None) == (data.delivery_trip_id is None):
        raise BadRequestError("Provide exactly one of carrier_id or delivery_trip_id")

    if data.carrier_id is not None:
        carrier = await get_partner(db, data.carrier_id)
        if not carrier.is_carrier or not carrier.is_active:
            raise BadRequestError("Partner is not an active carrier")
        shp.carrier_id = carrier.id
        shp.tracking_number = data.tracking_number
        shp.delivery_trip_id = None
        shp.stop_sequence = None
    else:
        trip = (
            await db.execute(
                select(DeliveryTrip).where(
                    DeliveryTrip.warehouse_id == warehouse_id,
                    DeliveryTrip.id == data.delivery_trip_id,
                )
            )
        ).scalar_one_or_none()
        if trip is None or trip.status not in ("PLANNED", "LOADING"):
            raise ConflictError("Target delivery trip not found or not in PLANNED/LOADING")
        shp.carrier_id = None
        shp.tracking_number = None
        shp.delivery_trip_id = trip.id
        shp.stop_sequence = data.stop_sequence or 1

    now = datetime.now(UTC)
    shp.status = "SHIPPED"
    shp.shipped_at = now
    shp.shipped_by = actor_id
    db.add(
        ShipmentEvent(
            warehouse_id=warehouse_id,
            shipment_id=shp.id,
            event_type="PICKED_UP",
            description=f"Redispatched {shp.code}",
            occurred_at=now,
            source="MANUAL",
            recorded_by=actor_id,
        )
    )
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="shipment",
        entity_id=shp.id,
        action="REDISPATCH",
        warehouse_id=warehouse_id,
        from_status="FAILED",
        to_status="SHIPPED",
        details={
            "carrier_id": shp.carrier_id,
            "delivery_trip_id": shp.delivery_trip_id,
            "tracking_number": shp.tracking_number,
        },
    )
    return await get_shipment_detail(db, warehouse_id, shp.id)


async def list_shipment_events(
    db: AsyncSession, warehouse_id: int, shipment_id: int
) -> list[ShipmentEventRead]:
    await _get_shipment(db, warehouse_id, shipment_id)
    rows = (
        (
            await db.execute(
                select(ShipmentEvent)
                .where(
                    ShipmentEvent.warehouse_id == warehouse_id,
                    ShipmentEvent.shipment_id == shipment_id,
                )
                .order_by(ShipmentEvent.occurred_at.asc(), ShipmentEvent.id.asc())
            )
        )
        .scalars()
        .all()
    )
    return [ShipmentEventRead.model_validate(r) for r in rows]


async def record_shipment_event(
    db: AsyncSession,
    warehouse_id: int,
    shipment_id: int,
    data: ShipmentEventCreate,
    actor_id: int,
) -> ShipmentEventRead:
    shp = await _get_shipment(db, warehouse_id, shipment_id)
    ev = ShipmentEvent(
        warehouse_id=warehouse_id,
        shipment_id=shp.id,
        event_type=data.event_type,
        location_text=data.location_text,
        description=data.description,
        occurred_at=data.occurred_at or datetime.now(UTC),
        source=data.source,
        recorded_by=actor_id,
    )
    db.add(ev)
    await db.flush()
    await db.refresh(ev)
    return ShipmentEventRead.model_validate(ev)


async def return_failed_shipment(
    db: AsyncSession,
    warehouse_id: int,
    shipment_id: int,
    data: ReturnFailedShipmentRequest,
    actor_id: int,
) -> ShipmentDetailRead:
    shp = await _get_shipment(db, warehouse_id, shipment_id, lock=True)
    if shp.status != "FAILED":
        raise ConflictError("Only FAILED shipments can be marked RETURNED")

    ret_loc = await get_location(db, warehouse_id, data.return_location_id)
    if ret_loc.location_type != "RETURNS":
        raise BadRequestError("return_location_id must be a RETURNS location")

    so = await get_so(db, warehouse_id, shp.sales_order_id)
    items = (
        (
            await db.execute(
                select(PackageItem)
                .join(Package, Package.id == PackageItem.package_id)
                .where(Package.shipment_id == shp.id)
                .order_by(PackageItem.id.asc())
            )
        )
        .scalars()
        .all()
    )
    if not items:
        raise BadRequestError("Shipment has no packed items to return")

    ret_code = await next_doc_code(db, warehouse_id, "RET")
    ret = ReturnOrder(
        warehouse_id=warehouse_id,
        code=ret_code,
        return_type="CUSTOMER",
        status="REQUESTED",
        partner_id=so.customer_id,
        sales_order_id=so.id,
        reason_code="DELIVERY_FAILED",
        location_id=ret_loc.id,
        note=data.note or f"Auto-created from failed shipment {shp.code}",
        created_by=actor_id,
    )
    db.add(ret)
    await db.flush()

    for idx, item in enumerate(items, start=1):
        db.add(
            ReturnOrderLine(
                warehouse_id=warehouse_id,
                return_order_id=ret.id,
                line_no=idx,
                product_id=item.product_id,
                lot_id=item.lot_id,
                sales_order_line_id=item.sales_order_line_id,
                expected_qty=item.qty,
            )
        )

    shp.status = "RETURNED"
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="shipment",
        entity_id=shp.id,
        action="RETURN_CREATED",
        warehouse_id=warehouse_id,
        from_status="FAILED",
        to_status="RETURNED",
        details={"return_order_id": ret.id, "return_order_code": ret.code},
    )
    return await get_shipment_detail(db, warehouse_id, shp.id)


async def cancel_shipment(
    db: AsyncSession, warehouse_id: int, shipment_id: int, actor_id: int
) -> ShipmentDetailRead:
    shp = await _get_shipment(db, warehouse_id, shipment_id, lock=True)
    if shp.status not in ("PACKING", "PACKED"):
        raise ConflictError(f"Cannot cancel shipment in status {shp.status}")
    prev = shp.status
    shp.status = "CANCELLED"
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="shipment",
        entity_id=shp.id,
        action="CANCEL",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="CANCELLED",
    )
    return await get_shipment_detail(db, warehouse_id, shp.id)
