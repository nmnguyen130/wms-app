from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.auth.models import UserWarehouseRole
from app.modules.catalog.models import Product
from app.modules.inventory.models import (
    InventoryAdjustment,
    InventoryAdjustmentLine,
    StockBalance,
)
from app.modules.inventory.services import LedgerEntryInput, post_ledger_entries
from app.modules.locations.service import get_location
from app.modules.maintenance.models import (
    MaintenanceOrder,
    MaintenanceOrderPart,
    MaintenancePlan,
)
from app.modules.maintenance.schemas import (
    MaintenanceOrderAssignRequest,
    MaintenanceOrderCreate,
    MaintenanceOrderDetailRead,
    MaintenanceOrderPartCreate,
    MaintenanceOrderPartRead,
    MaintenanceOrderRead,
    MaintenanceOrderVerifyRequest,
)
from app.modules.maintenance.services.assets import get_asset
from app.modules.warehouses.service import next_doc_code
from app.security.rbac import WarehouseRole, enforce_distinct_actor


async def _get_mo(
    db: AsyncSession, warehouse_id: int, order_id: int, *, lock: bool = False
) -> MaintenanceOrder:
    stmt = select(MaintenanceOrder).where(
        MaintenanceOrder.warehouse_id == warehouse_id,
        MaintenanceOrder.id == order_id,
    )
    if lock:
        stmt = stmt.with_for_update()
    mo = (await db.execute(stmt)).scalar_one_or_none()
    if mo is None:
        raise NotFoundError(f"Maintenance order {order_id} not found")
    return mo


async def _restore_asset_if_idle(
    db: AsyncSession, warehouse_id: int, asset_id: int, excluding_order_id: int
) -> None:
    asset = await get_asset(db, warehouse_id, asset_id, lock=True)
    if asset.status != "IN_MAINTENANCE":
        return
    other_active = (
        await db.execute(
            select(MaintenanceOrder.id)
            .where(
                MaintenanceOrder.asset_id == asset_id,
                MaintenanceOrder.id != excluding_order_id,
                MaintenanceOrder.status.in_(("IN_PROGRESS", "WAITING_PARTS")),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if other_active is None:
        asset.status = "AVAILABLE"


async def list_maintenance_orders(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    status: str | None = None,
    order_type: str | None = None,
    asset_id: int | None = None,
    assigned_to: int | None = None,
    priority: int | None = None,
) -> Page[MaintenanceOrderRead]:
    stmt = select(MaintenanceOrder).where(MaintenanceOrder.warehouse_id == warehouse_id)
    if status is not None:
        stmt = stmt.where(MaintenanceOrder.status == status)
    if order_type is not None:
        stmt = stmt.where(MaintenanceOrder.order_type == order_type)
    if asset_id is not None:
        stmt = stmt.where(MaintenanceOrder.asset_id == asset_id)
    if assigned_to is not None:
        stmt = stmt.where(MaintenanceOrder.assigned_to == assigned_to)
    if priority is not None:
        stmt = stmt.where(MaintenanceOrder.priority == priority)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(MaintenanceOrder.priority.asc(), MaintenanceOrder.id.desc())
                .offset(params.offset)
                .limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([MaintenanceOrderRead.model_validate(r) for r in rows], total, params)


async def get_maintenance_order_detail(
    db: AsyncSession, warehouse_id: int, order_id: int
) -> MaintenanceOrderDetailRead:
    mo = await _get_mo(db, warehouse_id, order_id)
    parts = (
        (
            await db.execute(
                select(MaintenanceOrderPart)
                .where(MaintenanceOrderPart.maintenance_order_id == mo.id)
                .order_by(MaintenanceOrderPart.id.asc())
            )
        )
        .scalars()
        .all()
    )
    base = MaintenanceOrderRead.model_validate(mo)
    return MaintenanceOrderDetailRead(
        **base.model_dump(),
        parts=[MaintenanceOrderPartRead.model_validate(p) for p in parts],
    )


async def create_maintenance_order(
    db: AsyncSession, warehouse_id: int, data: MaintenanceOrderCreate, actor_id: int
) -> MaintenanceOrderDetailRead:
    asset = await get_asset(db, warehouse_id, data.asset_id)
    if asset.status == "RETIRED":
        raise ConflictError("Cannot request maintenance on a RETIRED asset")

    code = await next_doc_code(db, warehouse_id, "MNT")
    mo = MaintenanceOrder(
        warehouse_id=warehouse_id,
        code=code,
        asset_id=asset.id,
        order_type=data.order_type,
        status="REQUESTED",
        priority=data.priority,
        title=data.title.strip(),
        description=data.description,
        requested_by=actor_id,
        requested_at=datetime.now(UTC),
    )
    db.add(mo)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="maintenance_order",
        entity_id=mo.id,
        action="CREATE",
        warehouse_id=warehouse_id,
        to_status="REQUESTED",
        details={"order_type": data.order_type, "asset_id": asset.id},
    )
    return await get_maintenance_order_detail(db, warehouse_id, mo.id)


async def approve_maintenance_order(
    db: AsyncSession, warehouse_id: int, order_id: int, actor_id: int
) -> MaintenanceOrderDetailRead:
    mo = await _get_mo(db, warehouse_id, order_id, lock=True)
    if mo.status != "REQUESTED":
        raise ConflictError(f"Cannot approve maintenance order in status {mo.status}")

    mo.status = "APPROVED"
    mo.approved_by = actor_id
    mo.approved_at = datetime.now(UTC)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="maintenance_order",
        entity_id=mo.id,
        action="APPROVE",
        warehouse_id=warehouse_id,
        from_status="REQUESTED",
        to_status="APPROVED",
    )
    return await get_maintenance_order_detail(db, warehouse_id, mo.id)


async def reject_maintenance_order(
    db: AsyncSession, warehouse_id: int, order_id: int, reason: str, actor_id: int
) -> MaintenanceOrderDetailRead:
    mo = await _get_mo(db, warehouse_id, order_id, lock=True)
    if mo.status != "REQUESTED":
        raise ConflictError(f"Cannot reject maintenance order in status {mo.status}")

    mo.status = "REJECTED"
    mo.cancel_reason = reason.strip()
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="maintenance_order",
        entity_id=mo.id,
        action="REJECT",
        warehouse_id=warehouse_id,
        from_status="REQUESTED",
        to_status="REJECTED",
        details={"reason": mo.cancel_reason},
    )
    return await get_maintenance_order_detail(db, warehouse_id, mo.id)


async def assign_maintenance_order(
    db: AsyncSession,
    warehouse_id: int,
    order_id: int,
    data: MaintenanceOrderAssignRequest,
    actor_id: int,
) -> MaintenanceOrderDetailRead:
    mo = await _get_mo(db, warehouse_id, order_id, lock=True)
    if mo.status not in ("APPROVED", "ASSIGNED"):
        raise ConflictError(f"Cannot assign maintenance order in status {mo.status}")
    if data.assigned_to is None and not (data.external_vendor and data.external_vendor.strip()):
        raise BadRequestError("Provide assigned_to or external_vendor")

    if data.assigned_to is not None:
        tech_role = (
            await db.execute(
                select(UserWarehouseRole).where(
                    UserWarehouseRole.user_id == data.assigned_to,
                    UserWarehouseRole.warehouse_id == warehouse_id,
                    UserWarehouseRole.role.in_(
                        (
                            WarehouseRole.MAINTENANCE_TECH.value,
                            WarehouseRole.SUPERVISOR.value,
                            WarehouseRole.WAREHOUSE_MANAGER.value,
                        )
                    ),
                )
            )
        ).scalar_one_or_none()
        if tech_role is None:
            raise BadRequestError("Assignee must hold MAINTENANCE_TECH (or SUP/WM) role")

    prev = mo.status
    mo.status = "ASSIGNED"
    mo.assigned_to = data.assigned_to
    mo.external_vendor = data.external_vendor.strip() if data.external_vendor else None
    mo.assigned_by = actor_id
    mo.assigned_at = datetime.now(UTC)
    if data.scheduled_date is not None:
        mo.scheduled_date = data.scheduled_date

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="maintenance_order",
        entity_id=mo.id,
        action="ASSIGN",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="ASSIGNED",
        details={"assigned_to": mo.assigned_to, "external_vendor": mo.external_vendor},
    )
    return await get_maintenance_order_detail(db, warehouse_id, mo.id)


async def start_maintenance_order(
    db: AsyncSession, warehouse_id: int, order_id: int, actor_id: int
) -> MaintenanceOrderDetailRead:
    mo = await _get_mo(db, warehouse_id, order_id, lock=True)
    if mo.status not in ("ASSIGNED", "WAITING_PARTS"):
        raise ConflictError(f"Cannot start maintenance order in status {mo.status}")

    asset = await get_asset(db, warehouse_id, mo.asset_id, lock=True)
    if asset.status == "RETIRED":
        raise ConflictError("Asset is RETIRED")

    prev = mo.status
    now = datetime.now(UTC)
    mo.status = "IN_PROGRESS"
    if mo.started_at is None:
        mo.started_at = now
    if mo.downtime_started_at is None:
        mo.downtime_started_at = now
    asset.status = "IN_MAINTENANCE"

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="maintenance_order",
        entity_id=mo.id,
        action="START",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="IN_PROGRESS",
    )
    return await get_maintenance_order_detail(db, warehouse_id, mo.id)


async def wait_parts_maintenance_order(
    db: AsyncSession, warehouse_id: int, order_id: int, actor_id: int
) -> MaintenanceOrderDetailRead:
    mo = await _get_mo(db, warehouse_id, order_id, lock=True)
    if mo.status != "IN_PROGRESS":
        raise ConflictError(f"Cannot mark WAITING_PARTS from status {mo.status}")

    mo.status = "WAITING_PARTS"
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="maintenance_order",
        entity_id=mo.id,
        action="WAIT_PARTS",
        warehouse_id=warehouse_id,
        from_status="IN_PROGRESS",
        to_status="WAITING_PARTS",
    )
    return await get_maintenance_order_detail(db, warehouse_id, mo.id)


async def add_maintenance_order_part(
    db: AsyncSession,
    warehouse_id: int,
    order_id: int,
    data: MaintenanceOrderPartCreate,
    actor_id: int,
) -> MaintenanceOrderPartRead:
    mo = await _get_mo(db, warehouse_id, order_id, lock=True)
    if mo.status not in ("IN_PROGRESS", "WAITING_PARTS"):
        raise ConflictError(f"Cannot add parts in status {mo.status}")

    if data.product_id is not None:
        prod = await db.get(Product, data.product_id)
        if prod is None:
            raise NotFoundError(f"Product {data.product_id} not found")
        if data.location_id is None:
            raise BadRequestError("location_id is required when product_id is specified")
        await get_location(db, warehouse_id, data.location_id)
        if prod.requires_lot and data.lot_id is None:
            raise BadRequestError(f"Product {prod.sku} requires lot_id")

        bal = (
            await db.execute(
                select(StockBalance)
                .where(
                    StockBalance.warehouse_id == warehouse_id,
                    StockBalance.location_id == data.location_id,
                    StockBalance.product_id == data.product_id,
                    StockBalance.lot_id.is_not_distinct_from(data.lot_id),
                    StockBalance.status == "AVAILABLE",
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if bal is None or bal.on_hand_qty - bal.reserved_qty < data.qty:
            raise ConflictError("Insufficient available stock for spare part")

        now = datetime.now(UTC)
        adj_code = await next_doc_code(db, warehouse_id, "ADJ")
        adj = InventoryAdjustment(
            warehouse_id=warehouse_id,
            code=adj_code,
            status="POSTED",
            reason_code="MAINTENANCE_USE",
            approval_required=False,
            note=f"Spare part for maintenance order {mo.code}",
            created_by=actor_id,
            submitted_at=now,
            posted_at=now,
        )
        db.add(adj)
        await db.flush()
        db.add(
            InventoryAdjustmentLine(
                warehouse_id=warehouse_id,
                adjustment_id=adj.id,
                line_no=1,
                location_id=data.location_id,
                product_id=data.product_id,
                lot_id=data.lot_id,
                stock_status="AVAILABLE",
                qty_delta=-data.qty,
            )
        )
        await post_ledger_entries(
            db,
            [
                LedgerEntryInput(
                    balance_id=bal.id,
                    warehouse_id=warehouse_id,
                    location_id=bal.location_id,
                    product_id=bal.product_id,
                    lot_id=bal.lot_id,
                    stock_status=bal.status,
                    qty_change=-data.qty,
                    movement_type="ADJUSTMENT",
                    source_type="ADJUSTMENT",
                    source_id=adj.id,
                    source_code=adj.code,
                    reason_code="MAINTENANCE_USE",
                    performed_by=actor_id,
                )
            ],
        )

    part = MaintenanceOrderPart(
        warehouse_id=warehouse_id,
        maintenance_order_id=mo.id,
        product_id=data.product_id,
        description=data.description.strip(),
        qty=data.qty,
        unit_cost=data.unit_cost,
        created_by=actor_id,
    )
    db.add(part)
    await db.flush()
    await db.refresh(part)
    return MaintenanceOrderPartRead.model_validate(part)


async def complete_maintenance_order(
    db: AsyncSession,
    warehouse_id: int,
    order_id: int,
    resolution_note: str | None,
    actor_id: int,
) -> MaintenanceOrderDetailRead:
    mo = await _get_mo(db, warehouse_id, order_id, lock=True)
    if mo.status not in ("IN_PROGRESS", "WAITING_PARTS"):
        raise ConflictError(f"Cannot complete maintenance order in status {mo.status}")

    prev = mo.status
    now = datetime.now(UTC)
    mo.status = "COMPLETED"
    mo.completed_by = actor_id
    mo.completed_at = now
    if mo.downtime_started_at is not None and mo.downtime_ended_at is None:
        mo.downtime_ended_at = now
    if resolution_note is not None:
        mo.resolution_note = resolution_note

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="maintenance_order",
        entity_id=mo.id,
        action="COMPLETE",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="COMPLETED",
    )
    return await get_maintenance_order_detail(db, warehouse_id, mo.id)


async def verify_maintenance_order(
    db: AsyncSession,
    warehouse_id: int,
    order_id: int,
    data: MaintenanceOrderVerifyRequest,
    verifier_id: int,
) -> MaintenanceOrderDetailRead:
    mo = await _get_mo(db, warehouse_id, order_id, lock=True)
    if mo.status != "COMPLETED":
        raise ConflictError(f"Cannot verify maintenance order in status {mo.status}")

    enforce_distinct_actor(
        verifier_id, mo.completed_by, "Technician cannot verify own maintenance work (SD4)"
    )

    now = datetime.now(UTC)
    if data.approve:
        mo.status = "CLOSED"
        mo.verified_by = verifier_id
        mo.verified_at = now
        if data.note is not None:
            mo.resolution_note = data.note

        await _restore_asset_if_idle(db, warehouse_id, mo.asset_id, mo.id)

        if mo.plan_id is not None:
            plan = (
                await db.execute(
                    select(MaintenancePlan)
                    .where(MaintenancePlan.id == mo.plan_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if plan is not None:
                today = now.date()
                plan.last_completed_on = today
                plan.next_due_date = today + timedelta(days=plan.interval_days)

        action, to_status = "VERIFY_CLOSE", "CLOSED"
    else:
        mo.status = "IN_PROGRESS"
        mo.completed_by = None
        mo.completed_at = None
        mo.downtime_ended_at = None
        if data.note is not None:
            mo.resolution_note = data.note
        action, to_status = "VERIFY_REWORK", "IN_PROGRESS"

    await db.flush()
    await record_audit(
        db,
        actor_id=verifier_id,
        entity_type="maintenance_order",
        entity_id=mo.id,
        action=action,
        warehouse_id=warehouse_id,
        from_status="COMPLETED",
        to_status=to_status,
    )
    return await get_maintenance_order_detail(db, warehouse_id, mo.id)


async def cancel_maintenance_order(
    db: AsyncSession, warehouse_id: int, order_id: int, reason: str, actor_id: int
) -> MaintenanceOrderDetailRead:
    mo = await _get_mo(db, warehouse_id, order_id, lock=True)
    if mo.status in ("CLOSED", "REJECTED", "CANCELLED"):
        raise ConflictError(f"Cannot cancel maintenance order in status {mo.status}")

    prev = mo.status
    mo.status = "CANCELLED"
    mo.cancel_reason = reason.strip()
    if mo.downtime_started_at is not None and mo.downtime_ended_at is None:
        mo.downtime_ended_at = datetime.now(UTC)

    await _restore_asset_if_idle(db, warehouse_id, mo.asset_id, mo.id)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="maintenance_order",
        entity_id=mo.id,
        action="CANCEL",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="CANCELLED",
        details={"reason": mo.cancel_reason},
    )
    return await get_maintenance_order_detail(db, warehouse_id, mo.id)
