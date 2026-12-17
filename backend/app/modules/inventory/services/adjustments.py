from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.catalog.models import Product
from app.modules.inventory.models import (
    InventoryAdjustment,
    InventoryAdjustmentLine,
    StockBalance,
)
from app.modules.inventory.schemas import (
    AdjustmentCreate,
    AdjustmentDetailRead,
    AdjustmentLineInput,
    AdjustmentLineRead,
    AdjustmentRead,
    AdjustmentUpdate,
)
from app.modules.inventory.services.ledger import (
    LedgerEntryInput,
    ensure_balance,
    post_ledger_entries,
)
from app.modules.locations.service import get_location
from app.modules.warehouses.service import next_doc_code
from app.security.rbac import (
    Permission,
    Principal,
    enforce_distinct_actor,
    has_warehouse_permission,
)


async def _validate_adjustment_lines(
    db: AsyncSession, warehouse_id: int, lines: list[AdjustmentLineInput]
) -> None:
    for line in lines:
        loc = await get_location(db, warehouse_id, line.location_id)
        if not loc.can_store_inventory:
            raise BadRequestError(f"Location {loc.code} cannot store inventory")
        prod = await db.get(Product, line.product_id)
        if prod is None:
            raise NotFoundError(f"Product {line.product_id} not found")
        if prod.requires_lot and line.lot_id is None:
            raise BadRequestError(f"Product {prod.sku} requires a lot_id")


async def _get_adjustment(
    db: AsyncSession, warehouse_id: int, adjustment_id: int, *, lock: bool = False
) -> InventoryAdjustment:
    stmt = select(InventoryAdjustment).where(
        InventoryAdjustment.warehouse_id == warehouse_id,
        InventoryAdjustment.id == adjustment_id,
    )
    if lock:
        stmt = stmt.with_for_update()
    adj = (await db.execute(stmt)).scalar_one_or_none()
    if adj is None:
        raise NotFoundError(f"Adjustment {adjustment_id} not found")
    return adj


async def _get_adjustment_lines(
    db: AsyncSession, adjustment_id: int
) -> list[InventoryAdjustmentLine]:
    return list(
        (
            await db.execute(
                select(InventoryAdjustmentLine)
                .where(InventoryAdjustmentLine.adjustment_id == adjustment_id)
                .order_by(InventoryAdjustmentLine.line_no.asc())
            )
        )
        .scalars()
        .all()
    )


async def list_adjustments(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    status: str | None = None,
    reason_code: str | None = None,
    created_by: int | None = None,
) -> Page[AdjustmentRead]:
    stmt = select(InventoryAdjustment).where(InventoryAdjustment.warehouse_id == warehouse_id)
    if status is not None:
        stmt = stmt.where(InventoryAdjustment.status == status)
    if reason_code is not None:
        stmt = stmt.where(InventoryAdjustment.reason_code == reason_code)
    if created_by is not None:
        stmt = stmt.where(InventoryAdjustment.created_by == created_by)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(InventoryAdjustment.id.desc())
                .offset(params.offset)
                .limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([AdjustmentRead.model_validate(r) for r in rows], total, params)


async def get_adjustment_detail(
    db: AsyncSession, warehouse_id: int, adjustment_id: int
) -> AdjustmentDetailRead:
    adj = await _get_adjustment(db, warehouse_id, adjustment_id)
    lines = await _get_adjustment_lines(db, adj.id)
    base = AdjustmentRead.model_validate(adj)
    return AdjustmentDetailRead(
        **base.model_dump(),
        lines=[AdjustmentLineRead.model_validate(line) for line in lines],
    )


async def create_adjustment(
    db: AsyncSession, warehouse_id: int, data: AdjustmentCreate, actor_id: int
) -> AdjustmentDetailRead:
    await _validate_adjustment_lines(db, warehouse_id, data.lines)
    code = await next_doc_code(db, warehouse_id, "ADJ")
    adj = InventoryAdjustment(
        warehouse_id=warehouse_id,
        code=code,
        status="DRAFT",
        reason_code=data.reason_code,
        approval_required=data.approval_required,
        note=data.note,
        created_by=actor_id,
    )
    db.add(adj)
    await db.flush()

    for idx, line in enumerate(data.lines, start=1):
        db.add(
            InventoryAdjustmentLine(
                warehouse_id=warehouse_id,
                adjustment_id=adj.id,
                line_no=idx,
                location_id=line.location_id,
                product_id=line.product_id,
                lot_id=line.lot_id,
                stock_status=line.stock_status,
                qty_delta=line.qty_delta,
                note=line.note,
            )
        )
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="inventory_adjustment",
        entity_id=adj.id,
        action="CREATE",
        warehouse_id=warehouse_id,
        to_status="DRAFT",
    )
    return await get_adjustment_detail(db, warehouse_id, adj.id)


def _ensure_creator_or_perm(
    principal: Principal, warehouse_id: int, created_by: int, perm: Permission
) -> None:
    if principal.id != created_by and not has_warehouse_permission(principal, warehouse_id, perm):
        raise ForbiddenError("Only the creator or an authorized user can modify this adjustment")


async def update_adjustment(
    db: AsyncSession,
    warehouse_id: int,
    adjustment_id: int,
    data: AdjustmentUpdate,
    principal: Principal,
) -> AdjustmentDetailRead:
    adj = await _get_adjustment(db, warehouse_id, adjustment_id, lock=True)
    _ensure_creator_or_perm(principal, warehouse_id, adj.created_by, Permission.INVENTORY_ADJUST)
    if adj.status != "DRAFT":
        raise ConflictError("Only DRAFT adjustments can be updated")

    if data.reason_code is not None:
        adj.reason_code = data.reason_code
    if data.approval_required is not None:
        adj.approval_required = data.approval_required
    if data.note is not None:
        adj.note = data.note

    if data.lines is not None:
        await _validate_adjustment_lines(db, warehouse_id, data.lines)
        existing_lines = await _get_adjustment_lines(db, adj.id)
        for old in existing_lines:
            await db.delete(old)
        await db.flush()
        for idx, line in enumerate(data.lines, start=1):
            db.add(
                InventoryAdjustmentLine(
                    warehouse_id=warehouse_id,
                    adjustment_id=adj.id,
                    line_no=idx,
                    location_id=line.location_id,
                    product_id=line.product_id,
                    lot_id=line.lot_id,
                    stock_status=line.stock_status,
                    qty_delta=line.qty_delta,
                    note=line.note,
                )
            )
    await db.flush()
    return await get_adjustment_detail(db, warehouse_id, adj.id)


async def delete_adjustment(
    db: AsyncSession, warehouse_id: int, adjustment_id: int, principal: Principal
) -> None:
    adj = await _get_adjustment(db, warehouse_id, adjustment_id, lock=True)
    _ensure_creator_or_perm(principal, warehouse_id, adj.created_by, Permission.INVENTORY_ADJUST)
    if adj.status != "DRAFT":
        raise ConflictError("Only DRAFT adjustments can be deleted")
    await db.delete(adj)
    await record_audit(
        db,
        actor_id=principal.id,
        entity_type="inventory_adjustment",
        entity_id=adjustment_id,
        action="DELETE",
        warehouse_id=warehouse_id,
        from_status="DRAFT",
    )


async def _post_adjustment(db: AsyncSession, adj: InventoryAdjustment, actor_id: int) -> None:
    lines = await _get_adjustment_lines(db, adj.id)
    if not lines:
        raise BadRequestError("Adjustment has no lines")

    bal_map: dict[int, StockBalance] = {}
    for line in lines:
        bal = await ensure_balance(
            db,
            adj.warehouse_id,
            line.location_id,
            line.product_id,
            line.lot_id,
            line.stock_status,
        )
        bal_map[line.id] = bal

    bal_ids = sorted({b.id for b in bal_map.values()})
    locked_rows = (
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
    locked_by_id = {b.id: b for b in locked_rows}

    deltas_by_bal: dict[int, Decimal] = {}
    for line in lines:
        bid = bal_map[line.id].id
        deltas_by_bal[bid] = deltas_by_bal.get(bid, Decimal("0")) + line.qty_delta

    for bid, total_delta in deltas_by_bal.items():
        b = locked_by_id[bid]
        projected = b.on_hand_qty + total_delta
        if projected < 0:
            raise ConflictError(f"Adjustment would result in negative stock on balance {bid}")
        if projected < b.reserved_qty:
            raise ConflictError(
                f"Adjustment cannot reduce balance {bid} below reserved_qty ({b.reserved_qty})"
            )

    entries = [
        LedgerEntryInput(
            balance_id=bal_map[line.id].id,
            warehouse_id=adj.warehouse_id,
            location_id=line.location_id,
            product_id=line.product_id,
            lot_id=line.lot_id,
            stock_status=line.stock_status,
            qty_change=line.qty_delta,
            movement_type="ADJUSTMENT",
            source_type="ADJUSTMENT",
            source_id=adj.id,
            source_code=adj.code,
            reason_code=adj.reason_code,
            performed_by=actor_id,
            note=line.note or adj.note,
        )
        for line in lines
    ]
    await post_ledger_entries(db, entries)
    adj.status = "POSTED"
    adj.posted_at = datetime.now(UTC)


async def submit_adjustment(
    db: AsyncSession, warehouse_id: int, adjustment_id: int, principal: Principal
) -> AdjustmentDetailRead:
    adj = await _get_adjustment(db, warehouse_id, adjustment_id, lock=True)
    _ensure_creator_or_perm(principal, warehouse_id, adj.created_by, Permission.INVENTORY_ADJUST)
    if adj.status != "DRAFT":
        raise ConflictError(f"Cannot submit adjustment in status {adj.status}")

    adj.submitted_at = datetime.now(UTC)
    if adj.approval_required:
        adj.status = "PENDING_APPROVAL"
    else:
        await _post_adjustment(db, adj, principal.id)

    await db.flush()
    await record_audit(
        db,
        actor_id=principal.id,
        entity_type="inventory_adjustment",
        entity_id=adj.id,
        action="SUBMIT",
        warehouse_id=warehouse_id,
        from_status="DRAFT",
        to_status=adj.status,
    )
    return await get_adjustment_detail(db, warehouse_id, adj.id)


async def approve_adjustment(
    db: AsyncSession, warehouse_id: int, adjustment_id: int, actor_id: int
) -> AdjustmentDetailRead:
    adj = await _get_adjustment(db, warehouse_id, adjustment_id, lock=True)
    if adj.status != "PENDING_APPROVAL":
        raise ConflictError(f"Cannot approve adjustment in status {adj.status}")
    enforce_distinct_actor(actor_id, adj.created_by, "Adjustment approver cannot be creator (SD2)")

    adj.approved_by = actor_id
    adj.approved_at = datetime.now(UTC)
    await _post_adjustment(db, adj, actor_id)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="inventory_adjustment",
        entity_id=adj.id,
        action="APPROVE",
        warehouse_id=warehouse_id,
        from_status="PENDING_APPROVAL",
        to_status="POSTED",
    )
    return await get_adjustment_detail(db, warehouse_id, adj.id)


async def reject_adjustment(
    db: AsyncSession,
    warehouse_id: int,
    adjustment_id: int,
    rejection_reason: str,
    actor_id: int,
) -> AdjustmentDetailRead:
    adj = await _get_adjustment(db, warehouse_id, adjustment_id, lock=True)
    if adj.status != "PENDING_APPROVAL":
        raise ConflictError(f"Cannot reject adjustment in status {adj.status}")
    adj.status = "REJECTED"
    adj.rejection_reason = rejection_reason.strip()
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="inventory_adjustment",
        entity_id=adj.id,
        action="REJECT",
        warehouse_id=warehouse_id,
        from_status="PENDING_APPROVAL",
        to_status="REJECTED",
        details={"rejection_reason": adj.rejection_reason},
    )
    return await get_adjustment_detail(db, warehouse_id, adj.id)


async def cancel_adjustment(
    db: AsyncSession, warehouse_id: int, adjustment_id: int, principal: Principal
) -> AdjustmentDetailRead:
    adj = await _get_adjustment(db, warehouse_id, adjustment_id, lock=True)
    _ensure_creator_or_perm(
        principal, warehouse_id, adj.created_by, Permission.INVENTORY_ADJUST_APPROVE
    )
    if adj.status not in ("DRAFT", "PENDING_APPROVAL"):
        raise ConflictError(f"Cannot cancel adjustment in status {adj.status}")
    old_status = adj.status
    adj.status = "CANCELLED"
    await db.flush()
    await record_audit(
        db,
        actor_id=principal.id,
        entity_type="inventory_adjustment",
        entity_id=adj.id,
        action="CANCEL",
        warehouse_id=warehouse_id,
        from_status=old_status,
        to_status="CANCELLED",
    )
    return await get_adjustment_detail(db, warehouse_id, adj.id)
