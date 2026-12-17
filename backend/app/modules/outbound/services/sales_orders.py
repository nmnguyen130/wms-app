from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.auth.service import get_service_account_id
from app.modules.catalog.models import Product
from app.modules.inventory.models import StockBalance
from app.modules.inventory.services import release_reservation
from app.modules.locations.models import Location
from app.modules.locations.service import suggest_putaway_location
from app.modules.outbound.models import SalesOrder, SalesOrderLine, Shipment
from app.modules.outbound.schemas import (
    SalesOrderCreate,
    SalesOrderDetailRead,
    SalesOrderLineInput,
    SalesOrderLineRead,
    SalesOrderRead,
    SalesOrderUpdate,
    ShipmentRead,
)
from app.modules.partners.service import get_partner
from app.modules.warehouses.service import next_doc_code
from app.modules.work.models import WorkOrder, WorkTask
from app.modules.work.services import add_work_task, create_work_order
from app.security.rbac import Permission, Principal, has_warehouse_permission


async def get_so(
    db: AsyncSession, warehouse_id: int, so_id: int, *, lock: bool = False
) -> SalesOrder:
    stmt = select(SalesOrder).where(SalesOrder.warehouse_id == warehouse_id, SalesOrder.id == so_id)
    if lock:
        stmt = stmt.with_for_update()
    so = (await db.execute(stmt)).scalar_one_or_none()
    if so is None:
        raise NotFoundError(f"Sales order {so_id} not found")
    return so


async def get_so_lines(db: AsyncSession, so_id: int, *, lock: bool = False) -> list[SalesOrderLine]:
    stmt = (
        select(SalesOrderLine)
        .where(SalesOrderLine.sales_order_id == so_id)
        .order_by(SalesOrderLine.line_no.asc())
    )
    if lock:
        stmt = stmt.with_for_update()
    return list((await db.execute(stmt)).scalars().all())


async def _validate_so_lines(db: AsyncSession, lines: list[SalesOrderLineInput]) -> None:
    for line in lines:
        prod = await db.get(Product, line.product_id)
        if prod is None or not prod.is_active:
            raise NotFoundError(f"Active product {line.product_id} not found")


async def _get_default_staging_location(db: AsyncSession, warehouse_id: int) -> Location | None:
    return (
        await db.execute(
            select(Location)
            .where(
                Location.warehouse_id == warehouse_id,
                Location.location_type == "STAGING",
                Location.is_active.is_(True),
            )
            .order_by(Location.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def list_sales_orders(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    status: str | None = None,
    customer_id: int | None = None,
    priority: int | None = None,
    search: str | None = None,
) -> Page[SalesOrderRead]:
    stmt = select(SalesOrder).where(SalesOrder.warehouse_id == warehouse_id)
    if status is not None:
        stmt = stmt.where(SalesOrder.status == status)
    if customer_id is not None:
        stmt = stmt.where(SalesOrder.customer_id == customer_id)
    if priority is not None:
        stmt = stmt.where(SalesOrder.priority == priority)
    if search:
        stmt = stmt.where(SalesOrder.code.ilike(f"%{search.strip()}%"))

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(SalesOrder.priority.asc(), SalesOrder.id.desc())
                .offset(params.offset)
                .limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([SalesOrderRead.model_validate(r) for r in rows], total, params)


async def get_sales_order_detail(
    db: AsyncSession, warehouse_id: int, so_id: int
) -> SalesOrderDetailRead:
    so = await get_so(db, warehouse_id, so_id)
    lines = await get_so_lines(db, so.id)
    shipments = (
        (
            await db.execute(
                select(Shipment).where(Shipment.sales_order_id == so.id).order_by(Shipment.id.asc())
            )
        )
        .scalars()
        .all()
    )
    base = SalesOrderRead.model_validate(so)
    return SalesOrderDetailRead(
        **base.model_dump(),
        lines=[SalesOrderLineRead.model_validate(line) for line in lines],
        shipments=[ShipmentRead.model_validate(s) for s in shipments],
    )


async def create_sales_order(
    db: AsyncSession, warehouse_id: int, data: SalesOrderCreate, actor_id: int
) -> SalesOrderDetailRead:
    customer = await get_partner(db, data.customer_id)
    if not customer.is_customer or not customer.is_active:
        raise BadRequestError("Partner is not an active customer")
    if data.carrier_id is not None:
        carrier = await get_partner(db, data.carrier_id)
        if not carrier.is_carrier or not carrier.is_active:
            raise BadRequestError("Preferred carrier is not an active carrier")
    await _validate_so_lines(db, data.lines)

    code = await next_doc_code(db, warehouse_id, "SO")
    so = SalesOrder(
        warehouse_id=warehouse_id,
        customer_id=data.customer_id,
        code=code,
        status="DRAFT",
        priority=data.priority,
        requested_ship_date=data.requested_ship_date,
        ship_to_name=data.ship_to_name,
        ship_to_address=data.ship_to_address,
        ship_to_phone=data.ship_to_phone,
        carrier_id=data.carrier_id,
        note=data.note,
        created_by=actor_id,
    )
    db.add(so)
    await db.flush()

    for idx, line in enumerate(data.lines, start=1):
        db.add(
            SalesOrderLine(
                warehouse_id=warehouse_id,
                sales_order_id=so.id,
                line_no=idx,
                product_id=line.product_id,
                ordered_qty=line.ordered_qty,
                unit_price=line.unit_price,
            )
        )
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="sales_order",
        entity_id=so.id,
        action="CREATE",
        warehouse_id=warehouse_id,
        to_status="DRAFT",
    )
    return await get_sales_order_detail(db, warehouse_id, so.id)


async def update_sales_order(
    db: AsyncSession, warehouse_id: int, so_id: int, data: SalesOrderUpdate, actor_id: int
) -> SalesOrderDetailRead:
    so = await get_so(db, warehouse_id, so_id, lock=True)
    if so.status != "DRAFT":
        raise ConflictError("Only DRAFT sales orders can be updated")

    if data.customer_id is not None:
        customer = await get_partner(db, data.customer_id)
        if not customer.is_customer or not customer.is_active:
            raise BadRequestError("Partner is not an active customer")
        so.customer_id = data.customer_id
    if data.carrier_id is not None:
        carrier = await get_partner(db, data.carrier_id)
        if not carrier.is_carrier or not carrier.is_active:
            raise BadRequestError("Carrier is not an active carrier")
        so.carrier_id = data.carrier_id

    for field in (
        "priority",
        "requested_ship_date",
        "ship_to_name",
        "ship_to_address",
        "ship_to_phone",
        "note",
    ):
        val = getattr(data, field)
        if val is not None:
            setattr(so, field, val)

    if data.lines is not None:
        await _validate_so_lines(db, data.lines)
        for old in await get_so_lines(db, so.id):
            await db.delete(old)
        await db.flush()
        for idx, line in enumerate(data.lines, start=1):
            db.add(
                SalesOrderLine(
                    warehouse_id=warehouse_id,
                    sales_order_id=so.id,
                    line_no=idx,
                    product_id=line.product_id,
                    ordered_qty=line.ordered_qty,
                    unit_price=line.unit_price,
                )
            )
    await db.flush()
    return await get_sales_order_detail(db, warehouse_id, so.id)


async def delete_sales_order(
    db: AsyncSession, warehouse_id: int, so_id: int, actor_id: int
) -> None:
    so = await get_so(db, warehouse_id, so_id, lock=True)
    if so.status != "DRAFT":
        raise ConflictError("Only DRAFT sales orders can be deleted")
    await db.delete(so)
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="sales_order",
        entity_id=so_id,
        action="DELETE",
        warehouse_id=warehouse_id,
        from_status="DRAFT",
    )


async def _allocate_so_locked(db: AsyncSession, so: SalesOrder) -> int:
    """FEFO allocation (Section 5.4). Returns number of pick tasks created."""
    lines = await get_so_lines(db, so.id, lock=True)
    staging = await _get_default_staging_location(db, so.warehouse_id)

    pick_wo = (
        await db.execute(
            select(WorkOrder)
            .where(
                WorkOrder.warehouse_id == so.warehouse_id,
                WorkOrder.sales_order_id == so.id,
                WorkOrder.work_type == "PICK",
                WorkOrder.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS")),
            )
            .with_for_update()
            .limit(1)
        )
    ).scalar_one_or_none()

    created_tasks = 0
    for line in lines:
        needed = line.ordered_qty - line.reserved_qty - line.picked_qty - line.cancelled_qty
        if needed <= 0:
            continue

        candidates = (
            await db.execute(
                text(
                    """
                    SELECT b.id, b.on_hand_qty - b.reserved_qty AS available
                    FROM stock_balances b
                    JOIN locations l ON l.id = b.location_id AND l.is_pickable AND l.is_active
                    LEFT JOIN lots lo ON lo.id = b.lot_id
                    WHERE b.warehouse_id = :wh
                      AND b.product_id = :product
                      AND b.status = 'AVAILABLE'
                      AND b.on_hand_qty > b.reserved_qty
                      AND (lo.expiry_date IS NULL OR lo.expiry_date > current_date)
                      AND NOT EXISTS (
                        SELECT 1 FROM cycle_count_lines c
                        WHERE c.location_id = b.location_id AND c.product_id = b.product_id
                          AND c.lot_id IS NOT DISTINCT FROM b.lot_id AND c.status <> 'ACCEPTED'
                      )
                    ORDER BY lo.expiry_date ASC NULLS LAST, l.pick_sequence ASC NULLS LAST, b.id ASC
                    FOR UPDATE OF b
                    """
                ),
                {"wh": so.warehouse_id, "product": line.product_id},
            )
        ).all()

        for cand in candidates:
            if needed <= 0:
                break
            take = min(needed, Decimal(cand.available))
            if take <= 0:
                continue
            if pick_wo is None:
                svc_actor = await get_service_account_id(db)
                due_at = (
                    datetime.combine(so.requested_ship_date, datetime.min.time(), tzinfo=UTC)
                    if so.requested_ship_date
                    else None
                )
                pick_wo = await create_work_order(
                    db,
                    warehouse_id=so.warehouse_id,
                    work_type="PICK",
                    created_by=svc_actor,
                    priority=so.priority,
                    sales_order_id=so.id,
                    due_at=due_at,
                )
            await add_work_task(
                db,
                work_order=pick_wo,
                source_balance_id=int(cand.id),
                to_location_id=staging.id if staging else None,
                expected_qty=take,
                sales_order_line_id=line.id,
            )
            line.reserved_qty += take
            needed -= take
            created_tasks += 1

    if created_tasks > 0 and so.status == "CONFIRMED":
        so.status = "ALLOCATED"
    await db.flush()
    return created_tasks


async def confirm_sales_order(
    db: AsyncSession, warehouse_id: int, so_id: int, actor_id: int
) -> SalesOrderDetailRead:
    so = await get_so(db, warehouse_id, so_id, lock=True)
    if so.status != "DRAFT":
        raise ConflictError(f"Cannot confirm sales order in status {so.status}")
    if not (so.ship_to_address and so.ship_to_address.strip()):
        raise BadRequestError("ship_to_address is required to confirm sales order")
    lines = await get_so_lines(db, so.id)
    if not lines:
        raise BadRequestError("Sales order must have at least one line")

    so.status = "CONFIRMED"
    so.confirmed_at = datetime.now(UTC)
    await db.flush()

    created = await _allocate_so_locked(db, so)
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="sales_order",
        entity_id=so.id,
        action="CONFIRM",
        warehouse_id=warehouse_id,
        from_status="DRAFT",
        to_status=so.status,
        details={"allocated_tasks": created},
    )
    return await get_sales_order_detail(db, warehouse_id, so.id)


async def allocate_sales_order(
    db: AsyncSession, warehouse_id: int, so_id: int, actor_id: int
) -> SalesOrderDetailRead:
    so = await get_so(db, warehouse_id, so_id, lock=True)
    if so.status not in ("CONFIRMED", "ALLOCATED", "PICKING"):
        raise ConflictError(f"Cannot allocate sales order in status {so.status}")
    prev = so.status
    created = await _allocate_so_locked(db, so)
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="sales_order",
        entity_id=so.id,
        action="ALLOCATE",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status=so.status,
        details={"allocated_tasks": created},
    )
    return await get_sales_order_detail(db, warehouse_id, so.id)


async def release_partial_sales_order(
    db: AsyncSession, warehouse_id: int, so_id: int, actor_id: int
) -> SalesOrderDetailRead:
    so = await get_so(db, warehouse_id, so_id, lock=True)
    if so.status != "PICKING":
        raise ConflictError("Only PICKING sales orders can be partially released")
    lines = await get_so_lines(db, so.id)
    if not any(line.picked_qty > 0 for line in lines):
        raise BadRequestError("At least one line must have picked_qty > 0")

    so.status = "PICKED"
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="sales_order",
        entity_id=so.id,
        action="RELEASE_PARTIAL",
        warehouse_id=warehouse_id,
        from_status="PICKING",
        to_status="PICKED",
    )
    return await get_sales_order_detail(db, warehouse_id, so.id)


async def cancel_sales_order(
    db: AsyncSession,
    warehouse_id: int,
    so_id: int,
    reason: str,
    putback_location_id: int | None,
    principal: Principal,
) -> SalesOrderDetailRead:
    so = await get_so(db, warehouse_id, so_id, lock=True)
    if so.status not in ("DRAFT", "CONFIRMED", "ALLOCATED", "PICKING"):
        raise ConflictError(f"Cannot cancel sales order in status {so.status}")

    if so.status in ("ALLOCATED", "PICKING") and not has_warehouse_permission(
        principal, warehouse_id, Permission.WAREHOUSE_WRITE
    ):
        raise ForbiddenError("Manager permission required to cancel an allocated/picking order")

    prev = so.status
    lines = await get_so_lines(db, so.id, lock=True)

    open_tasks = (
        (
            await db.execute(
                select(WorkTask)
                .join(WorkOrder, WorkOrder.id == WorkTask.work_order_id)
                .where(
                    WorkOrder.sales_order_id == so.id,
                    WorkOrder.work_type == "PICK",
                    WorkTask.status.in_(("PENDING", "SKIPPED")),
                )
                .order_by(WorkTask.id.asc())
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for t in open_tasks:
        await release_reservation(db, t.source_balance_id, t.expected_qty)
        t.status = "CANCELLED"

    pick_wos = (
        (
            await db.execute(
                select(WorkOrder)
                .where(
                    WorkOrder.sales_order_id == so.id,
                    WorkOrder.work_type == "PICK",
                    WorkOrder.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS")),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(UTC)
    for wo in pick_wos:
        wo.status = "CANCELLED"
        wo.cancelled_at = now
        wo.cancel_reason = reason

    staged_needed = [
        (line.product_id, line.picked_qty - line.shipped_qty)
        for line in lines
        if line.picked_qty > line.shipped_qty
    ]
    if staged_needed:
        staging = await _get_default_staging_location(db, warehouse_id)
        if staging is not None:
            move_wo = await create_work_order(
                db,
                warehouse_id=warehouse_id,
                work_type="MOVE",
                created_by=principal.id,
                note=f"Put-back from cancelled SO {so.code}",
            )
            for prod_id, qty_to_return in staged_needed:
                target_loc_id = putback_location_id
                if target_loc_id is None:
                    sug = await suggest_putaway_location(db, warehouse_id, prod_id)
                    target_loc_id = sug.id if sug else None
                bal = (
                    await db.execute(
                        select(StockBalance)
                        .where(
                            StockBalance.warehouse_id == warehouse_id,
                            StockBalance.location_id == staging.id,
                            StockBalance.product_id == prod_id,
                            StockBalance.status == "AVAILABLE",
                            StockBalance.on_hand_qty > StockBalance.reserved_qty,
                        )
                        .order_by(StockBalance.id.asc())
                        .limit(1)
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if bal is not None:
                    take = min(qty_to_return, bal.on_hand_qty - bal.reserved_qty)
                    if take > 0:
                        await add_work_task(
                            db,
                            work_order=move_wo,
                            source_balance_id=bal.id,
                            to_location_id=target_loc_id,
                            expected_qty=take,
                        )

    for line in lines:
        line.reserved_qty = Decimal("0")
        line.cancelled_qty = line.ordered_qty - line.picked_qty

    so.status = "CANCELLED"
    await db.flush()
    await record_audit(
        db,
        actor_id=principal.id,
        entity_type="sales_order",
        entity_id=so.id,
        action="CANCEL",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="CANCELLED",
        details={"reason": reason},
    )
    return await get_sales_order_detail(db, warehouse_id, so.id)
