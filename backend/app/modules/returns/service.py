from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.auth.service import get_service_account_id
from app.modules.catalog.models import Lot, Product
from app.modules.inbound.models import Receipt
from app.modules.inventory.models import (
    InventoryAdjustment,
    InventoryAdjustmentLine,
    StockBalance,
)
from app.modules.inventory.services import (
    LedgerEntryInput,
    ensure_balance,
    post_ledger_entries,
)
from app.modules.locations.models import Location
from app.modules.locations.service import get_location, suggest_putaway_location
from app.modules.outbound.models import SalesOrder, SalesOrderLine
from app.modules.partners.service import get_partner
from app.modules.returns.models import ReturnOrder, ReturnOrderLine
from app.modules.returns.schemas import (
    ReturnApproveRequest,
    ReturnDispositionRequest,
    ReturnOrderCreate,
    ReturnOrderDetailRead,
    ReturnOrderLineRead,
    ReturnOrderRead,
    ReturnReceiveLineRequest,
)
from app.modules.warehouses.service import next_doc_code
from app.modules.work.models import WorkOrder
from app.modules.work.schemas import WorkOrderRead
from app.modules.work.services import add_work_task, create_work_order
from app.security.rbac import (
    Permission,
    Principal,
    enforce_distinct_actor,
    has_warehouse_permission,
)


async def _get_return(
    db: AsyncSession, warehouse_id: int, return_id: int, *, lock: bool = False
) -> ReturnOrder:
    stmt = select(ReturnOrder).where(
        ReturnOrder.warehouse_id == warehouse_id, ReturnOrder.id == return_id
    )
    if lock:
        stmt = stmt.with_for_update()
    ret = (await db.execute(stmt)).scalar_one_or_none()
    if ret is None:
        raise NotFoundError(f"Return order {return_id} not found")
    return ret


async def _get_return_lines(
    db: AsyncSession, return_id: int, *, lock: bool = False
) -> list[ReturnOrderLine]:
    stmt = (
        select(ReturnOrderLine)
        .where(ReturnOrderLine.return_order_id == return_id)
        .order_by(ReturnOrderLine.line_no.asc())
    )
    if lock:
        stmt = stmt.with_for_update()
    return list((await db.execute(stmt)).scalars().all())


async def list_return_orders(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    return_type: str | None = None,
    status: str | None = None,
    partner_id: int | None = None,
    sales_order_id: int | None = None,
    receipt_id: int | None = None,
) -> Page[ReturnOrderRead]:
    stmt = select(ReturnOrder).where(ReturnOrder.warehouse_id == warehouse_id)
    if return_type is not None:
        stmt = stmt.where(ReturnOrder.return_type == return_type)
    if status is not None:
        stmt = stmt.where(ReturnOrder.status == status)
    if partner_id is not None:
        stmt = stmt.where(ReturnOrder.partner_id == partner_id)
    if sales_order_id is not None:
        stmt = stmt.where(ReturnOrder.sales_order_id == sales_order_id)
    if receipt_id is not None:
        stmt = stmt.where(ReturnOrder.receipt_id == receipt_id)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(ReturnOrder.id.desc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([ReturnOrderRead.model_validate(r) for r in rows], total, params)


async def get_return_order_detail(
    db: AsyncSession, warehouse_id: int, return_id: int
) -> ReturnOrderDetailRead:
    ret = await _get_return(db, warehouse_id, return_id)
    lines = await _get_return_lines(db, ret.id)
    wos = (
        (
            await db.execute(
                select(WorkOrder)
                .where(
                    WorkOrder.warehouse_id == warehouse_id,
                    WorkOrder.return_order_id == ret.id,
                )
                .order_by(WorkOrder.id.asc())
            )
        )
        .scalars()
        .all()
    )
    base = ReturnOrderRead.model_validate(ret)
    return ReturnOrderDetailRead(
        **base.model_dump(),
        lines=[ReturnOrderLineRead.model_validate(ln) for ln in lines],
        work_orders=[WorkOrderRead.model_validate(w) for w in wos],
    )


async def create_return_order(
    db: AsyncSession, warehouse_id: int, data: ReturnOrderCreate, actor_id: int
) -> ReturnOrderDetailRead:
    partner = await get_partner(db, data.partner_id)
    if not partner.is_active:
        raise BadRequestError("Partner is not active")

    if data.return_type == "CUSTOMER":
        if not partner.is_customer:
            raise BadRequestError("Partner must be a customer for CUSTOMER return")
        if data.receipt_id is not None:
            raise BadRequestError("receipt_id is not allowed on CUSTOMER return")
        if data.sales_order_id is not None:
            so = await db.get(SalesOrder, data.sales_order_id)
            if so is None or so.warehouse_id != warehouse_id:
                raise NotFoundError(f"Sales order {data.sales_order_id} not found")
        if data.location_id is not None:
            loc = await get_location(db, warehouse_id, data.location_id)
            if loc.location_type != "RETURNS":
                raise BadRequestError("location_id must be a RETURNS location")
    else:
        if not partner.is_supplier:
            raise BadRequestError("Partner must be a supplier for SUPPLIER return")
        if data.sales_order_id is not None:
            raise BadRequestError("sales_order_id is not allowed on SUPPLIER return")
        if data.receipt_id is not None:
            rcv = await db.get(Receipt, data.receipt_id)
            if rcv is None or rcv.warehouse_id != warehouse_id:
                raise NotFoundError(f"Receipt {data.receipt_id} not found")

    for ln in data.lines:
        prod = await db.get(Product, ln.product_id)
        if prod is None:
            raise NotFoundError(f"Product {ln.product_id} not found")
        if ln.sales_order_line_id is not None:
            so_ln = await db.get(SalesOrderLine, ln.sales_order_line_id)
            if so_ln is None or so_ln.warehouse_id != warehouse_id:
                raise NotFoundError(f"Sales order line {ln.sales_order_line_id} not found")

    code = await next_doc_code(db, warehouse_id, "RET")
    ret = ReturnOrder(
        warehouse_id=warehouse_id,
        code=code,
        return_type=data.return_type,
        status="REQUESTED",
        partner_id=data.partner_id,
        sales_order_id=data.sales_order_id,
        receipt_id=data.receipt_id,
        reason_code=data.reason_code,
        location_id=data.location_id,
        note=data.note,
        created_by=actor_id,
    )
    db.add(ret)
    await db.flush()

    for idx, ln in enumerate(data.lines, start=1):
        db.add(
            ReturnOrderLine(
                warehouse_id=warehouse_id,
                return_order_id=ret.id,
                line_no=idx,
                product_id=ln.product_id,
                lot_id=ln.lot_id,
                sales_order_line_id=ln.sales_order_line_id,
                expected_qty=ln.expected_qty,
                note=ln.note,
            )
        )
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="return_order",
        entity_id=ret.id,
        action="CREATE",
        warehouse_id=warehouse_id,
        to_status="REQUESTED",
        details={"return_type": data.return_type},
    )
    return await get_return_order_detail(db, warehouse_id, ret.id)


async def approve_return_order(
    db: AsyncSession,
    warehouse_id: int,
    return_id: int,
    data: ReturnApproveRequest | None,
    actor_id: int,
) -> ReturnOrderDetailRead:
    ret = await _get_return(db, warehouse_id, return_id, lock=True)
    if ret.status != "REQUESTED":
        raise ConflictError(f"Cannot approve return order in status {ret.status}")
    enforce_distinct_actor(actor_id, ret.created_by, "Requester cannot approve own return (SD3)")

    if ret.return_type == "CUSTOMER":
        loc_id = data.location_id if (data and data.location_id is not None) else ret.location_id
        if loc_id is None:
            default_ret_loc = (
                await db.execute(
                    select(Location.id)
                    .where(
                        Location.warehouse_id == warehouse_id,
                        Location.location_type == "RETURNS",
                        Location.is_active.is_(True),
                    )
                    .order_by(Location.id.asc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if default_ret_loc is None:
                raise BadRequestError("location_id (RETURNS location) is required")
            loc_id = int(default_ret_loc)
        else:
            loc = await get_location(db, warehouse_id, loc_id)
            if loc.location_type != "RETURNS":
                raise BadRequestError("Customer return location_id must be a RETURNS location")
        ret.location_id = loc_id

    now = datetime.now(UTC)
    ret.status = "APPROVED"
    ret.approved_by = actor_id
    ret.approved_at = now
    await db.flush()

    if ret.return_type == "CUSTOMER":
        svc_actor = await get_service_account_id(db)
        await create_work_order(
            db,
            warehouse_id=warehouse_id,
            work_type="RECEIVE",
            created_by=svc_actor,
            priority=4,
            return_order_id=ret.id,
        )

    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="return_order",
        entity_id=ret.id,
        action="APPROVE",
        warehouse_id=warehouse_id,
        from_status="REQUESTED",
        to_status="APPROVED",
    )
    return await get_return_order_detail(db, warehouse_id, ret.id)


async def reject_return_order(
    db: AsyncSession, warehouse_id: int, return_id: int, reason: str, actor_id: int
) -> ReturnOrderDetailRead:
    ret = await _get_return(db, warehouse_id, return_id, lock=True)
    if ret.status != "REQUESTED":
        raise ConflictError(f"Cannot reject return order in status {ret.status}")
    enforce_distinct_actor(actor_id, ret.created_by, "Requester cannot reject own return (SD3)")

    ret.status = "REJECTED"
    ret.cancel_reason = reason.strip()
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="return_order",
        entity_id=ret.id,
        action="REJECT",
        warehouse_id=warehouse_id,
        from_status="REQUESTED",
        to_status="REJECTED",
        details={"reason": ret.cancel_reason},
    )
    return await get_return_order_detail(db, warehouse_id, ret.id)


async def cancel_return_order(
    db: AsyncSession,
    warehouse_id: int,
    return_id: int,
    reason: str,
    principal: Principal,
) -> ReturnOrderDetailRead:
    ret = await _get_return(db, warehouse_id, return_id, lock=True)
    if ret.status not in ("REQUESTED", "APPROVED"):
        raise ConflictError(f"Cannot cancel return order in status {ret.status}")
    if ret.created_by != principal.id and not has_warehouse_permission(
        principal, warehouse_id, Permission.RETURNS_APPROVE
    ):
        raise ForbiddenError("Only requester or warehouse manager can cancel return order")

    prev = ret.status
    ret.status = "CANCELLED"
    ret.cancel_reason = reason.strip()

    open_wos = (
        (
            await db.execute(
                select(WorkOrder)
                .where(
                    WorkOrder.warehouse_id == warehouse_id,
                    WorkOrder.return_order_id == ret.id,
                    WorkOrder.status.notin_(("COMPLETED", "CANCELLED")),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(UTC)
    for wo in open_wos:
        wo.status = "CANCELLED"
        wo.cancelled_at = now
        wo.cancel_reason = ret.cancel_reason

    await db.flush()
    await record_audit(
        db,
        actor_id=principal.id,
        entity_type="return_order",
        entity_id=ret.id,
        action="CANCEL",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="CANCELLED",
        details={"reason": ret.cancel_reason},
    )
    return await get_return_order_detail(db, warehouse_id, ret.id)


async def receive_customer_return_line(
    db: AsyncSession,
    warehouse_id: int,
    return_id: int,
    line_id: int,
    data: ReturnReceiveLineRequest,
    actor_id: int,
) -> ReturnOrderLineRead:
    ret = await _get_return(db, warehouse_id, return_id, lock=True)
    if ret.return_type != "CUSTOMER":
        raise BadRequestError("Only CUSTOMER returns can be received")
    if ret.status not in ("APPROVED", "IN_PROGRESS"):
        raise ConflictError(f"Cannot receive return in status {ret.status}")
    if ret.location_id is None:
        raise BadRequestError("Return order location_id is not set")

    line = (
        await db.execute(
            select(ReturnOrderLine)
            .where(
                ReturnOrderLine.warehouse_id == warehouse_id,
                ReturnOrderLine.return_order_id == ret.id,
                ReturnOrderLine.id == line_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if line is None:
        raise NotFoundError(f"Return order line {line_id} not found")

    prod = await db.get(Product, line.product_id)
    assert prod is not None
    lot_id = data.lot_id or line.lot_id
    if lot_id is None and data.lot_number:
        existing_lot = (
            await db.execute(
                select(Lot).where(Lot.product_id == prod.id, Lot.lot_number == data.lot_number)
            )
        ).scalar_one_or_none()
        if existing_lot is not None:
            lot_id = existing_lot.id
        else:
            new_lot = Lot(
                product_id=prod.id,
                lot_number=data.lot_number,
                manufactured_date=data.manufactured_date,
                expiry_date=data.expiry_date,
            )
            db.add(new_lot)
            await db.flush()
            lot_id = new_lot.id

    if prod.requires_lot and lot_id is None:
        raise BadRequestError(f"Product {prod.sku} requires lot_id")
    if prod.requires_expiry:
        lot_obj = await db.get(Lot, lot_id) if lot_id else None
        if lot_obj is None or lot_obj.expiry_date is None:
            raise BadRequestError(f"Product {prod.sku} requires expiry_date on lot")

    bal = await ensure_balance(db, warehouse_id, ret.location_id, prod.id, lot_id, "QC_HOLD")
    await post_ledger_entries(
        db,
        [
            LedgerEntryInput(
                balance_id=bal.id,
                warehouse_id=warehouse_id,
                location_id=ret.location_id,
                product_id=prod.id,
                lot_id=lot_id,
                stock_status="QC_HOLD",
                qty_change=data.qty,
                movement_type="CUSTOMER_RETURN",
                source_type="RETURN_LINE",
                source_id=line.id,
                source_code=ret.code,
                reason_code=ret.reason_code,
                performed_by=actor_id,
                note=data.note,
            )
        ],
    )

    line.lot_id = lot_id
    line.actual_qty += data.qty
    if ret.status == "APPROVED":
        ret.status = "IN_PROGRESS"

    now = datetime.now(UTC)
    rcv_wo = (
        await db.execute(
            select(WorkOrder)
            .where(
                WorkOrder.warehouse_id == warehouse_id,
                WorkOrder.return_order_id == ret.id,
                WorkOrder.work_type == "RECEIVE",
                WorkOrder.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS")),
            )
            .with_for_update()
            .limit(1)
        )
    ).scalar_one_or_none()
    if rcv_wo is not None and rcv_wo.status in ("OPEN", "ASSIGNED"):
        if rcv_wo.status == "OPEN":
            rcv_wo.assigned_to = actor_id
            rcv_wo.assigned_by = actor_id
            rcv_wo.assigned_at = now
        rcv_wo.started_at = rcv_wo.started_at or now
        rcv_wo.status = "IN_PROGRESS"

    await db.flush()
    await db.refresh(line)
    return ReturnOrderLineRead.model_validate(line)


async def disposition_customer_return_line(
    db: AsyncSession,
    warehouse_id: int,
    return_id: int,
    line_id: int,
    data: ReturnDispositionRequest,
    actor_id: int,
) -> ReturnOrderLineRead:
    ret = await _get_return(db, warehouse_id, return_id, lock=True)
    if ret.return_type != "CUSTOMER":
        raise BadRequestError("Disposition applies only to CUSTOMER returns")
    if ret.status != "IN_PROGRESS":
        raise ConflictError(f"Cannot disposition return in status {ret.status}")
    if ret.location_id is None:
        raise BadRequestError("Return location_id is missing")

    line = (
        await db.execute(
            select(ReturnOrderLine)
            .where(
                ReturnOrderLine.warehouse_id == warehouse_id,
                ReturnOrderLine.return_order_id == ret.id,
                ReturnOrderLine.id == line_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if line is None:
        raise NotFoundError(f"Return order line {line_id} not found")
    if line.actual_qty <= 0:
        raise ConflictError("Line has no received quantity to disposition")
    if line.disposition is not None:
        raise ConflictError(f"Line already dispositioned as {line.disposition}")

    qc_hold_bal = await ensure_balance(
        db, warehouse_id, ret.location_id, line.product_id, line.lot_id, "QC_HOLD"
    )
    qty = line.actual_qty
    now = datetime.now(UTC)

    if data.disposition == "RESTOCK":
        avail_bal = await ensure_balance(
            db, warehouse_id, ret.location_id, line.product_id, line.lot_id, "AVAILABLE"
        )
        await post_ledger_entries(
            db,
            [
                LedgerEntryInput(
                    balance_id=qc_hold_bal.id,
                    warehouse_id=warehouse_id,
                    location_id=ret.location_id,
                    product_id=line.product_id,
                    lot_id=line.lot_id,
                    stock_status="QC_HOLD",
                    qty_change=-qty,
                    movement_type="QC_ACCEPT",
                    source_type="RETURN_LINE",
                    source_id=line.id,
                    source_code=ret.code,
                    performed_by=actor_id,
                    note=data.note,
                ),
                LedgerEntryInput(
                    balance_id=avail_bal.id,
                    warehouse_id=warehouse_id,
                    location_id=ret.location_id,
                    product_id=line.product_id,
                    lot_id=line.lot_id,
                    stock_status="AVAILABLE",
                    qty_change=qty,
                    movement_type="QC_ACCEPT",
                    source_type="RETURN_LINE",
                    source_id=line.id,
                    source_code=ret.code,
                    performed_by=actor_id,
                    note=data.note,
                ),
            ],
        )
        svc_actor = await get_service_account_id(db)
        putaway_wo = (
            await db.execute(
                select(WorkOrder)
                .where(
                    WorkOrder.warehouse_id == warehouse_id,
                    WorkOrder.return_order_id == ret.id,
                    WorkOrder.work_type == "PUTAWAY",
                    WorkOrder.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS")),
                )
                .with_for_update()
                .limit(1)
            )
        ).scalar_one_or_none()
        if putaway_wo is None:
            putaway_wo = await create_work_order(
                db,
                warehouse_id=warehouse_id,
                work_type="PUTAWAY",
                created_by=svc_actor,
                priority=4,
                return_order_id=ret.id,
            )
        dest_loc = await suggest_putaway_location(db, warehouse_id, line.product_id)
        await add_work_task(
            db,
            work_order=putaway_wo,
            source_balance_id=avail_bal.id,
            to_location_id=dest_loc.id if dest_loc else None,
            expected_qty=qty,
            return_line_id=line.id,
        )
    elif data.disposition == "QUARANTINE":
        quar_bal = await ensure_balance(
            db, warehouse_id, ret.location_id, line.product_id, line.lot_id, "QUARANTINE"
        )
        await post_ledger_entries(
            db,
            [
                LedgerEntryInput(
                    balance_id=qc_hold_bal.id,
                    warehouse_id=warehouse_id,
                    location_id=ret.location_id,
                    product_id=line.product_id,
                    lot_id=line.lot_id,
                    stock_status="QC_HOLD",
                    qty_change=-qty,
                    movement_type="QC_REJECT",
                    source_type="RETURN_LINE",
                    source_id=line.id,
                    source_code=ret.code,
                    performed_by=actor_id,
                    note=data.note,
                ),
                LedgerEntryInput(
                    balance_id=quar_bal.id,
                    warehouse_id=warehouse_id,
                    location_id=ret.location_id,
                    product_id=line.product_id,
                    lot_id=line.lot_id,
                    stock_status="QUARANTINE",
                    qty_change=qty,
                    movement_type="QC_REJECT",
                    source_type="RETURN_LINE",
                    source_id=line.id,
                    source_code=ret.code,
                    performed_by=actor_id,
                    note=data.note,
                ),
            ],
        )
    else:  # SCRAP
        adj_code = await next_doc_code(db, warehouse_id, "ADJ")
        adj = InventoryAdjustment(
            warehouse_id=warehouse_id,
            code=adj_code,
            status="POSTED",
            reason_code="DAMAGE",
            approval_required=False,
            note=data.note or f"Scrap from customer return {ret.code}",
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
                location_id=ret.location_id,
                product_id=line.product_id,
                lot_id=line.lot_id,
                stock_status="QC_HOLD",
                qty_delta=-qty,
            )
        )
        await post_ledger_entries(
            db,
            [
                LedgerEntryInput(
                    balance_id=qc_hold_bal.id,
                    warehouse_id=warehouse_id,
                    location_id=ret.location_id,
                    product_id=line.product_id,
                    lot_id=line.lot_id,
                    stock_status="QC_HOLD",
                    qty_change=-qty,
                    movement_type="ADJUSTMENT",
                    source_type="ADJUSTMENT",
                    source_id=adj.id,
                    source_code=adj.code,
                    reason_code="DAMAGE",
                    performed_by=actor_id,
                    note=data.note,
                )
            ],
        )

    line.disposition = data.disposition
    if data.note is not None:
        line.note = data.note

    # Close RECEIVE WO once all lines are dispositioned
    all_lines = await _get_return_lines(db, ret.id, lock=True)
    if all(ln.disposition is not None for ln in all_lines):
        rcv_wo = (
            await db.execute(
                select(WorkOrder)
                .where(
                    WorkOrder.warehouse_id == warehouse_id,
                    WorkOrder.return_order_id == ret.id,
                    WorkOrder.work_type == "RECEIVE",
                    WorkOrder.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS")),
                )
                .with_for_update()
                .limit(1)
            )
        ).scalar_one_or_none()
        if rcv_wo is not None:
            if rcv_wo.assigned_to is None:
                rcv_wo.assigned_to = actor_id
                rcv_wo.assigned_by = actor_id
                rcv_wo.assigned_at = now
            rcv_wo.started_at = rcv_wo.started_at or now
            rcv_wo.completed_by = actor_id
            rcv_wo.completed_at = now
            rcv_wo.status = "COMPLETED"
        ret.status = "COMPLETED"
        ret.completed_at = now

    await db.flush()
    await db.refresh(line)
    return ReturnOrderLineRead.model_validate(line)


async def allocate_supplier_return(
    db: AsyncSession, warehouse_id: int, return_id: int, actor_id: int
) -> ReturnOrderDetailRead:
    ret = await _get_return(db, warehouse_id, return_id, lock=True)
    if ret.return_type != "SUPPLIER":
        raise BadRequestError("Only SUPPLIER returns can be allocated for picking")
    if ret.status != "APPROVED":
        raise ConflictError(f"Cannot allocate supplier return in status {ret.status}")

    staging = (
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
    if staging is None:
        raise BadRequestError("No active STAGING location configured in warehouse")

    lines = await _get_return_lines(db, ret.id, lock=True)
    svc_actor = await get_service_account_id(db)
    pick_wo: WorkOrder | None = None
    tasks_created = 0

    for line in lines:
        needed = line.expected_qty - line.actual_qty
        if needed <= 0:
            continue
        lot_filter = "AND b.lot_id = :lot_id" if line.lot_id is not None else ""
        params_map: dict[str, object] = {"wh": warehouse_id, "product": line.product_id}
        if line.lot_id is not None:
            params_map["lot_id"] = line.lot_id
        candidates = (
            await db.execute(
                text(
                    f"""
                    SELECT b.id, b.on_hand_qty - b.reserved_qty AS available
                    FROM stock_balances b
                    JOIN locations l ON l.id = b.location_id AND l.is_active
                    WHERE b.warehouse_id = :wh
                      AND b.product_id = :product
                      {lot_filter}
                      AND b.status IN ('QUARANTINE', 'AVAILABLE')
                      AND l.location_type <> 'STAGING'
                      AND b.on_hand_qty > b.reserved_qty
                      AND NOT EXISTS (
                        SELECT 1 FROM cycle_count_lines c
                        WHERE c.location_id = b.location_id AND c.product_id = b.product_id
                          AND c.lot_id IS NOT DISTINCT FROM b.lot_id AND c.status <> 'ACCEPTED'
                      )
                    ORDER BY CASE WHEN b.status = 'QUARANTINE' THEN 0 ELSE 1 END, b.id ASC
                    FOR UPDATE OF b
                    """
                ),
                params_map,
            )
        ).all()
        for cand in candidates:
            if needed <= 0:
                break
            take = min(needed, Decimal(cand.available))
            if take <= 0:
                continue
            if pick_wo is None:
                pick_wo = await create_work_order(
                    db,
                    warehouse_id=warehouse_id,
                    work_type="PICK",
                    created_by=svc_actor,
                    priority=4,
                    return_order_id=ret.id,
                )
            await add_work_task(
                db,
                work_order=pick_wo,
                source_balance_id=int(cand.id),
                to_location_id=staging.id,
                expected_qty=take,
                return_line_id=line.id,
            )
            needed -= take
            tasks_created += 1

    if tasks_created == 0:
        raise ConflictError("No available or quarantine stock found to allocate supplier return")

    ret.status = "IN_PROGRESS"
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="return_order",
        entity_id=ret.id,
        action="ALLOCATE",
        warehouse_id=warehouse_id,
        from_status="APPROVED",
        to_status="IN_PROGRESS",
        details={"tasks_created": tasks_created},
    )
    return await get_return_order_detail(db, warehouse_id, ret.id)


async def dispatch_supplier_return(
    db: AsyncSession, warehouse_id: int, return_id: int, actor_id: int
) -> ReturnOrderDetailRead:
    ret = await _get_return(db, warehouse_id, return_id, lock=True)
    if ret.return_type != "SUPPLIER":
        raise BadRequestError("Only SUPPLIER returns can be dispatched")
    if ret.status != "IN_PROGRESS":
        raise ConflictError(f"Cannot dispatch supplier return in status {ret.status}")

    staging = (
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
    if staging is None:
        raise BadRequestError("No active STAGING location configured")

    lines = await _get_return_lines(db, ret.id, lock=True)
    entries: list[LedgerEntryInput] = []
    for line in lines:
        qty = line.expected_qty
        bal = (
            await db.execute(
                select(StockBalance)
                .where(
                    StockBalance.warehouse_id == warehouse_id,
                    StockBalance.location_id == staging.id,
                    StockBalance.product_id == line.product_id,
                    StockBalance.lot_id.is_not_distinct_from(line.lot_id),
                    StockBalance.on_hand_qty - StockBalance.reserved_qty >= qty,
                )
                .order_by(StockBalance.id.asc())
                .with_for_update()
                .limit(1)
            )
        ).scalar_one_or_none()
        if bal is None:
            raise ConflictError(
                f"Insufficient staged stock for return line {line.line_no} "
                f"(product {line.product_id})"
            )
        entries.append(
            LedgerEntryInput(
                balance_id=bal.id,
                warehouse_id=warehouse_id,
                location_id=bal.location_id,
                product_id=bal.product_id,
                lot_id=bal.lot_id,
                stock_status=bal.status,
                qty_change=-qty,
                movement_type="SUPPLIER_RETURN",
                source_type="RETURN_LINE",
                source_id=line.id,
                source_code=ret.code,
                reason_code=ret.reason_code,
                performed_by=actor_id,
            )
        )
        line.actual_qty = qty

    await post_ledger_entries(db, entries)

    now = datetime.now(UTC)
    wo = await create_work_order(
        db,
        warehouse_id=warehouse_id,
        work_type="DISPATCH",
        created_by=actor_id,
        priority=4,
        return_order_id=ret.id,
        assigned_to=actor_id,
        auto_start=True,
    )
    wo.completed_by = actor_id
    wo.completed_at = now
    wo.status = "COMPLETED"

    ret.status = "COMPLETED"
    ret.completed_at = now
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="return_order",
        entity_id=ret.id,
        action="DISPATCH",
        warehouse_id=warehouse_id,
        from_status="IN_PROGRESS",
        to_status="COMPLETED",
    )
    return await get_return_order_detail(db, warehouse_id, ret.id)


async def complete_return_order(
    db: AsyncSession, warehouse_id: int, return_id: int, actor_id: int
) -> ReturnOrderDetailRead:
    ret = await _get_return(db, warehouse_id, return_id, lock=True)
    if ret.status != "IN_PROGRESS":
        raise ConflictError(f"Cannot complete return order in status {ret.status}")

    now = datetime.now(UTC)
    ret.status = "COMPLETED"
    ret.completed_at = now
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="return_order",
        entity_id=ret.id,
        action="COMPLETE",
        warehouse_id=warehouse_id,
        from_status="IN_PROGRESS",
        to_status="COMPLETED",
    )
    return await get_return_order_detail(db, warehouse_id, ret.id)
