from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.auth.service import get_service_account_id
from app.modules.inventory.models import (
    CycleCount,
    CycleCountLine,
    InventoryAdjustment,
    InventoryAdjustmentLine,
    StockBalance,
)
from app.modules.inventory.schemas import (
    CycleCountCreate,
    CycleCountDetailRead,
    CycleCountLineRead,
    CycleCountRead,
)
from app.modules.inventory.services.ledger import (
    LedgerEntryInput,
    post_ledger_entries,
)
from app.modules.warehouses.service import next_doc_code
from app.modules.work.models import WorkOrder
from app.modules.work.services.exceptions import create_exception_record
from app.modules.work.services.orders import create_work_order
from app.security.rbac import (
    Permission,
    Principal,
    enforce_distinct_actor,
    has_warehouse_permission,
)


async def _get_cycle_count(
    db: AsyncSession, warehouse_id: int, count_id: int, *, lock: bool = False
) -> CycleCount:
    stmt = select(CycleCount).where(
        CycleCount.warehouse_id == warehouse_id,
        CycleCount.id == count_id,
    )
    if lock:
        stmt = stmt.with_for_update()
    cc = (await db.execute(stmt)).scalar_one_or_none()
    if cc is None:
        raise NotFoundError(f"Cycle count {count_id} not found")
    return cc


async def _get_cycle_count_lines(
    db: AsyncSession, count_id: int, *, lock: bool = False
) -> list[CycleCountLine]:
    stmt = (
        select(CycleCountLine)
        .where(CycleCountLine.cycle_count_id == count_id)
        .order_by(CycleCountLine.id.asc())
    )
    if lock:
        stmt = stmt.with_for_update()
    return list((await db.execute(stmt)).scalars().all())


async def _get_count_work_order(
    db: AsyncSession, warehouse_id: int, count_id: int, *, lock: bool = False
) -> WorkOrder | None:
    stmt = (
        select(WorkOrder)
        .where(
            WorkOrder.warehouse_id == warehouse_id,
            WorkOrder.cycle_count_id == count_id,
            WorkOrder.work_type == "COUNT",
        )
        .order_by(WorkOrder.id.desc())
        .limit(1)
    )
    if lock:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


def _serialize_detail(
    cc: CycleCount, lines: list[CycleCountLine], *, mask_blind: bool
) -> CycleCountDetailRead:
    base = CycleCountRead.model_validate(cc)
    serialized_lines: list[CycleCountLineRead] = []
    for line in lines:
        item = CycleCountLineRead.model_validate(line)
        if mask_blind:
            item.system_qty = None
            item.variance_qty = None
        serialized_lines.append(item)
    return CycleCountDetailRead(**base.model_dump(), lines=serialized_lines)


async def list_cycle_counts(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    status: str | None = None,
    count_type: str | None = None,
) -> Page[CycleCountRead]:
    stmt = select(CycleCount).where(CycleCount.warehouse_id == warehouse_id)
    if status is not None:
        stmt = stmt.where(CycleCount.status == status)
    if count_type is not None:
        stmt = stmt.where(CycleCount.count_type == count_type)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(CycleCount.id.desc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([CycleCountRead.model_validate(r) for r in rows], total, params)


async def create_cycle_count(
    db: AsyncSession, warehouse_id: int, data: CycleCountCreate, actor_id: int
) -> CycleCountDetailRead:
    if data.count_type in ("CYCLE", "SPOT") and not data.location_ids and not data.product_ids:
        raise BadRequestError("location_ids or product_ids is required for CYCLE/SPOT counts")

    code = await next_doc_code(db, warehouse_id, "CNT")
    scope_note = data.note or ""
    if data.location_ids or data.product_ids:
        scope_meta = f"[scope locs={data.location_ids or []} prods={data.product_ids or []}]"
        scope_note = f"{scope_note} {scope_meta}".strip()

    cc = CycleCount(
        warehouse_id=warehouse_id,
        code=code,
        count_type=data.count_type,
        status="PLANNED",
        planned_date=data.planned_date,
        blind_count=data.blind_count,
        note=scope_note or None,
        created_by=actor_id,
    )
    db.add(cc)
    await db.flush()

    if data.location_ids or data.product_ids:
        # Pre-seed target balances if specified, or snapshot at start()
        pass

    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="cycle_count",
        entity_id=cc.id,
        action="CREATE",
        warehouse_id=warehouse_id,
        to_status="PLANNED",
        details={"count_type": data.count_type, "blind_count": data.blind_count},
    )
    return CycleCountDetailRead(**CycleCountRead.model_validate(cc).model_dump(), lines=[])


async def get_cycle_count_detail(
    db: AsyncSession, warehouse_id: int, count_id: int, principal: Principal
) -> CycleCountDetailRead:
    cc = await _get_cycle_count(db, warehouse_id, count_id)
    lines = await _get_cycle_count_lines(db, cc.id)
    can_review = has_warehouse_permission(principal, warehouse_id, Permission.WORK_REVIEW)
    mask_blind = cc.blind_count and cc.status == "COUNTING" and not can_review
    return _serialize_detail(cc, lines, mask_blind=mask_blind)


async def start_cycle_count(
    db: AsyncSession,
    warehouse_id: int,
    count_id: int,
    actor_id: int,
    *,
    location_ids: list[int] | None = None,
    product_ids: list[int] | None = None,
) -> CycleCountDetailRead:
    cc = await _get_cycle_count(db, warehouse_id, count_id, lock=True)
    if cc.status != "PLANNED":
        raise ConflictError(f"Cannot start cycle count in status {cc.status}")

    stmt = select(StockBalance).where(
        StockBalance.warehouse_id == warehouse_id,
        StockBalance.on_hand_qty > 0,
    )
    if location_ids:
        stmt = stmt.where(StockBalance.location_id.in_(location_ids))
    if product_ids:
        stmt = stmt.where(StockBalance.product_id.in_(product_ids))

    balances = list(
        (await db.execute(stmt.order_by(StockBalance.id.asc()).with_for_update())).scalars().all()
    )
    if not balances:
        raise BadRequestError("No non-zero stock balances matched cycle count scope")

    lines: list[CycleCountLine] = []
    for bal in balances:
        line = CycleCountLine(
            warehouse_id=warehouse_id,
            cycle_count_id=cc.id,
            location_id=bal.location_id,
            product_id=bal.product_id,
            lot_id=bal.lot_id,
            stock_status=bal.status,
            system_qty=bal.on_hand_qty,
            status="PENDING",
        )
        db.add(line)
        lines.append(line)

    cc.status = "COUNTING"
    await db.flush()

    svc_actor = await get_service_account_id(db)
    await create_work_order(
        db,
        warehouse_id=warehouse_id,
        work_type="COUNT",
        created_by=svc_actor,
        priority=3,
        cycle_count_id=cc.id,
        due_at=datetime.combine(cc.planned_date, datetime.min.time(), tzinfo=UTC)
        if cc.planned_date
        else None,
    )
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="cycle_count",
        entity_id=cc.id,
        action="START",
        warehouse_id=warehouse_id,
        from_status="PLANNED",
        to_status="COUNTING",
        details={"line_count": len(lines)},
    )
    await db.refresh(cc)
    lines = await _get_cycle_count_lines(db, cc.id)
    return _serialize_detail(cc, lines, mask_blind=cc.blind_count)


async def record_cycle_count_line(
    db: AsyncSession,
    warehouse_id: int,
    count_id: int,
    line_id: int,
    counted_qty: Decimal,
    note: str | None,
    actor_id: int,
) -> CycleCountLineRead:
    cc = await _get_cycle_count(db, warehouse_id, count_id, lock=True)
    if cc.status != "COUNTING":
        raise ConflictError(f"Cannot record count in status {cc.status}")

    line = (
        await db.execute(
            select(CycleCountLine)
            .where(
                CycleCountLine.warehouse_id == warehouse_id,
                CycleCountLine.cycle_count_id == count_id,
                CycleCountLine.id == line_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if line is None:
        raise NotFoundError(f"Cycle count line {line_id} not found")
    if line.status not in ("PENDING", "RECOUNT"):
        raise ConflictError(f"Cannot record line in status {line.status}")

    now = datetime.now(UTC)
    wo = await _get_count_work_order(db, warehouse_id, count_id, lock=True)
    if wo is not None and wo.status in ("OPEN", "ASSIGNED"):
        if wo.status == "OPEN":
            wo.assigned_to = actor_id
            wo.assigned_by = actor_id
            wo.assigned_at = now
        wo.started_at = wo.started_at or now
        wo.status = "IN_PROGRESS"

    line.counted_qty = counted_qty
    line.counted_by = actor_id
    line.counted_at = now
    if note is not None:
        line.note = note

    if counted_qty == line.system_qty:
        line.status = "ACCEPTED"
    else:
        line.status = "COUNTED"
        if wo is not None:
            wo.requires_review = True
        await create_exception_record(
            db,
            warehouse_id=warehouse_id,
            exception_type="COUNT_VARIANCE",
            description=(
                f"Cycle count {cc.code} variance at loc={line.location_id} "
                f"prod={line.product_id}: counted={counted_qty}, system={line.system_qty}"
            ),
            reported_by=actor_id,
            work_order_id=wo.id if wo else None,
            product_id=line.product_id,
            lot_id=line.lot_id,
            location_id=line.location_id,
            expected_qty=line.system_qty,
            actual_qty=counted_qty,
        )

    await db.flush()
    await db.refresh(line)
    res = CycleCountLineRead.model_validate(line)
    if cc.blind_count:
        res.system_qty = None
        res.variance_qty = None
    return res


async def submit_cycle_count(
    db: AsyncSession, warehouse_id: int, count_id: int, actor_id: int
) -> CycleCountDetailRead:
    cc = await _get_cycle_count(db, warehouse_id, count_id, lock=True)
    if cc.status != "COUNTING":
        raise ConflictError(f"Cannot submit cycle count in status {cc.status}")

    lines = await _get_cycle_count_lines(db, cc.id, lock=True)
    pending = [ln for ln in lines if ln.status in ("PENDING", "RECOUNT")]
    if pending:
        raise ConflictError(f"{len(pending)} line(s) still require counting")

    cc.status = "RECONCILING"
    now = datetime.now(UTC)
    has_variance = any(ln.status == "COUNTED" for ln in lines)

    wo = await _get_count_work_order(db, warehouse_id, cc.id, lock=True)
    if wo is not None and wo.status in ("OPEN", "ASSIGNED", "IN_PROGRESS"):
        if wo.assigned_to is None:
            wo.assigned_to = actor_id
            wo.assigned_by = actor_id
            wo.assigned_at = now
        wo.started_at = wo.started_at or now
        wo.completed_by = actor_id
        wo.completed_at = now
        wo.requires_review = has_variance
        wo.status = "PENDING_REVIEW" if has_variance else "COMPLETED"

    await db.flush()
    await db.refresh(cc)
    lines = await _get_cycle_count_lines(db, cc.id)
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="cycle_count",
        entity_id=cc.id,
        action="SUBMIT",
        warehouse_id=warehouse_id,
        from_status="COUNTING",
        to_status="RECONCILING",
        details={"has_variance": has_variance},
    )
    return _serialize_detail(cc, lines, mask_blind=False)


async def recount_cycle_count_line(
    db: AsyncSession,
    warehouse_id: int,
    count_id: int,
    line_id: int,
    note: str | None,
    reviewer_id: int,
) -> CycleCountLineRead:
    cc = await _get_cycle_count(db, warehouse_id, count_id, lock=True)
    if cc.status not in ("COUNTING", "RECONCILING"):
        raise ConflictError(f"Cannot request recount in status {cc.status}")

    line = (
        await db.execute(
            select(CycleCountLine)
            .where(
                CycleCountLine.warehouse_id == warehouse_id,
                CycleCountLine.cycle_count_id == count_id,
                CycleCountLine.id == line_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if line is None:
        raise NotFoundError(f"Cycle count line {line_id} not found")
    if line.status != "COUNTED":
        raise ConflictError(f"Only COUNTED lines can be marked for recount (got {line.status})")

    enforce_distinct_actor(
        reviewer_id, line.counted_by, "Counter cannot review their own count line (SD5)"
    )

    line.status = "RECOUNT"
    if note is not None:
        line.note = note
    cc.status = "COUNTING"

    wo = await _get_count_work_order(db, warehouse_id, cc.id, lock=True)
    if wo is not None and wo.status == "PENDING_REVIEW":
        wo.status = "IN_PROGRESS"
        wo.completed_by = None
        wo.completed_at = None

    await db.flush()
    await db.refresh(line)
    await record_audit(
        db,
        actor_id=reviewer_id,
        entity_type="cycle_count_line",
        entity_id=line.id,
        action="RECOUNT",
        warehouse_id=warehouse_id,
        from_status="COUNTED",
        to_status="RECOUNT",
    )
    return CycleCountLineRead.model_validate(line)


async def accept_cycle_count_line(
    db: AsyncSession,
    warehouse_id: int,
    count_id: int,
    line_id: int,
    reviewer_id: int,
) -> CycleCountLineRead:
    cc = await _get_cycle_count(db, warehouse_id, count_id, lock=True)
    if cc.status != "RECONCILING":
        raise ConflictError(f"Cannot accept line in status {cc.status}")

    line = (
        await db.execute(
            select(CycleCountLine)
            .where(
                CycleCountLine.warehouse_id == warehouse_id,
                CycleCountLine.cycle_count_id == count_id,
                CycleCountLine.id == line_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if line is None:
        raise NotFoundError(f"Cycle count line {line_id} not found")
    if line.status != "COUNTED":
        raise ConflictError(f"Cannot accept line in status {line.status}")

    enforce_distinct_actor(
        reviewer_id, line.counted_by, "Counter cannot accept their own variance (SD5)"
    )

    line.status = "ACCEPTED"
    await db.flush()
    await db.refresh(line)
    await record_audit(
        db,
        actor_id=reviewer_id,
        entity_type="cycle_count_line",
        entity_id=line.id,
        action="ACCEPT",
        warehouse_id=warehouse_id,
        from_status="COUNTED",
        to_status="ACCEPTED",
    )
    return CycleCountLineRead.model_validate(line)


async def complete_cycle_count(
    db: AsyncSession, warehouse_id: int, count_id: int, reviewer_id: int
) -> CycleCountDetailRead:
    cc = await _get_cycle_count(db, warehouse_id, count_id, lock=True)
    if cc.status != "RECONCILING":
        raise ConflictError(f"Cannot complete cycle count in status {cc.status}")

    lines = await _get_cycle_count_lines(db, cc.id, lock=True)
    unaccepted = [ln for ln in lines if ln.status != "ACCEPTED"]
    if unaccepted:
        raise ConflictError(f"{len(unaccepted)} line(s) are not yet ACCEPTED")

    for ln in lines:
        if ln.counted_qty != ln.system_qty:
            enforce_distinct_actor(
                reviewer_id,
                ln.counted_by,
                "Counter cannot approve cycle count variance adjustment (SD5)",
            )

    now = datetime.now(UTC)
    # Lock balances in ascending order & compute live delta = counted_qty - current on_hand_qty
    deltas: list[tuple[CycleCountLine, StockBalance, Decimal]] = []
    for ln in lines:
        bal = (
            await db.execute(
                select(StockBalance)
                .where(
                    StockBalance.warehouse_id == warehouse_id,
                    StockBalance.location_id == ln.location_id,
                    StockBalance.product_id == ln.product_id,
                    StockBalance.lot_id.is_not_distinct_from(ln.lot_id),
                    StockBalance.status == ln.stock_status,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if bal is None:
            raise NotFoundError("Target stock balance missing during cycle count completion")
        assert ln.counted_qty is not None
        delta = ln.counted_qty - bal.on_hand_qty
        if delta != 0:
            if bal.on_hand_qty + delta < bal.reserved_qty:
                raise ConflictError(
                    f"Cannot adjust balance {bal.id} below reserved_qty ({bal.reserved_qty})"
                )
            deltas.append((ln, bal, delta))

    if deltas:
        adj_code = await next_doc_code(db, warehouse_id, "ADJ")
        adj = InventoryAdjustment(
            warehouse_id=warehouse_id,
            code=adj_code,
            status="POSTED",
            reason_code="COUNT_VARIANCE",
            cycle_count_id=cc.id,
            approval_required=False,
            note=f"Auto-posted from cycle count {cc.code}",
            created_by=reviewer_id,
            submitted_at=now,
            posted_at=now,
        )
        db.add(adj)
        await db.flush()

        ledger_entries: list[LedgerEntryInput] = []
        for idx, (ln, bal, delta) in enumerate(deltas, start=1):
            db.add(
                InventoryAdjustmentLine(
                    warehouse_id=warehouse_id,
                    adjustment_id=adj.id,
                    line_no=idx,
                    location_id=ln.location_id,
                    product_id=ln.product_id,
                    lot_id=ln.lot_id,
                    stock_status=ln.stock_status,
                    qty_delta=delta,
                )
            )
            ledger_entries.append(
                LedgerEntryInput(
                    balance_id=bal.id,
                    warehouse_id=warehouse_id,
                    location_id=bal.location_id,
                    product_id=bal.product_id,
                    lot_id=bal.lot_id,
                    stock_status=bal.status,
                    qty_change=delta,
                    movement_type="ADJUSTMENT",
                    source_type="ADJUSTMENT",
                    source_id=adj.id,
                    source_code=adj.code,
                    reason_code="COUNT_VARIANCE",
                    performed_by=reviewer_id,
                )
            )
        await post_ledger_entries(db, ledger_entries)

    wo = await _get_count_work_order(db, warehouse_id, cc.id, lock=True)
    if wo is not None and wo.status == "PENDING_REVIEW":
        enforce_distinct_actor(
            reviewer_id, wo.completed_by, "Counter cannot review their own COUNT work order (SD1)"
        )
        wo.reviewed_by = reviewer_id
        wo.reviewed_at = now
        wo.status = "COMPLETED"

    cc.status = "COMPLETED"
    cc.completed_at = now
    await db.flush()
    await db.refresh(cc)
    lines = await _get_cycle_count_lines(db, cc.id)
    await record_audit(
        db,
        actor_id=reviewer_id,
        entity_type="cycle_count",
        entity_id=cc.id,
        action="COMPLETE",
        warehouse_id=warehouse_id,
        from_status="RECONCILING",
        to_status="COMPLETED",
        details={"adjusted_lines": len(deltas)},
    )
    return _serialize_detail(cc, lines, mask_blind=False)


async def cancel_cycle_count(
    db: AsyncSession, warehouse_id: int, count_id: int, reason: str, actor_id: int
) -> CycleCountDetailRead:
    cc = await _get_cycle_count(db, warehouse_id, count_id, lock=True)
    if cc.status not in ("PLANNED", "COUNTING", "RECONCILING"):
        raise ConflictError(f"Cannot cancel cycle count in status {cc.status}")

    prev = cc.status
    cc.status = "CANCELLED"
    lines = await _get_cycle_count_lines(db, cc.id, lock=True)
    for ln in lines:
        if ln.status != "ACCEPTED":
            # Keep snapshot audit trail; deleting unposted lines releases allocation locks
            pass
    for ln in lines:
        await db.delete(ln)

    wo = await _get_count_work_order(db, warehouse_id, cc.id, lock=True)
    if wo is not None and wo.status not in ("COMPLETED", "CANCELLED"):
        wo.status = "CANCELLED"
        wo.cancelled_at = datetime.now(UTC)
        wo.cancel_reason = reason

    await db.flush()
    await db.refresh(cc)
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="cycle_count",
        entity_id=cc.id,
        action="CANCEL",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="CANCELLED",
        details={"reason": reason},
    )
    return _serialize_detail(cc, [], mask_blind=False)
