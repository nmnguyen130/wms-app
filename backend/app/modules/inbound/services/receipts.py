from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.auth.service import get_service_account_id
from app.modules.catalog.models import Product
from app.modules.catalog.service import convert_to_base_qty, find_or_create_lot
from app.modules.inbound.models import PurchaseOrderLine, Receipt, ReceiptLine
from app.modules.inbound.schemas import (
    ReceiptCreate,
    ReceiptDetailRead,
    ReceiptLineRead,
    ReceiptRead,
    ReceiveLineRequest,
)
from app.modules.inbound.services.purchase_orders import get_po, refresh_po_status
from app.modules.inventory.models import StockBalance
from app.modules.inventory.services import (
    LedgerEntryInput,
    ensure_balance,
    post_ledger_entries,
    release_reservation,
)
from app.modules.locations.service import get_location, suggest_putaway_location
from app.modules.warehouses.service import next_doc_code
from app.modules.work.models import OperationException, WorkOrder, WorkTask
from app.modules.work.services import (
    add_work_task,
    create_exception_record,
    create_work_order,
)


async def get_receipt(
    db: AsyncSession, warehouse_id: int, receipt_id: int, *, lock: bool = False
) -> Receipt:
    stmt = select(Receipt).where(Receipt.warehouse_id == warehouse_id, Receipt.id == receipt_id)
    if lock:
        stmt = stmt.with_for_update()
    rec = (await db.execute(stmt)).scalar_one_or_none()
    if rec is None:
        raise NotFoundError(f"Receipt {receipt_id} not found")
    return rec


async def ensure_open_work_order_for_receipt(
    db: AsyncSession, warehouse_id: int, receipt_id: int, work_type: str
) -> WorkOrder:
    existing = (
        await db.execute(
            select(WorkOrder)
            .where(
                WorkOrder.warehouse_id == warehouse_id,
                WorkOrder.receipt_id == receipt_id,
                WorkOrder.work_type == work_type,
                WorkOrder.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS")),
            )
            .with_for_update()
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    svc_actor = await get_service_account_id(db)
    return await create_work_order(
        db,
        warehouse_id=warehouse_id,
        work_type=work_type,
        created_by=svc_actor,
        receipt_id=receipt_id,
    )


async def list_receipts(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    status: str | None = None,
    purchase_order_id: int | None = None,
) -> Page[ReceiptRead]:
    stmt = select(Receipt).where(Receipt.warehouse_id == warehouse_id)
    if status is not None:
        stmt = stmt.where(Receipt.status == status)
    if purchase_order_id is not None:
        stmt = stmt.where(Receipt.purchase_order_id == purchase_order_id)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(Receipt.id.desc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([ReceiptRead.model_validate(r) for r in rows], total, params)


async def get_receipt_detail(
    db: AsyncSession, warehouse_id: int, receipt_id: int
) -> ReceiptDetailRead:
    rec = await get_receipt(db, warehouse_id, receipt_id)
    lines = (
        (
            await db.execute(
                select(ReceiptLine)
                .where(ReceiptLine.receipt_id == rec.id)
                .order_by(ReceiptLine.id.asc())
            )
        )
        .scalars()
        .all()
    )
    base = ReceiptRead.model_validate(rec)
    return ReceiptDetailRead(
        **base.model_dump(),
        lines=[ReceiptLineRead.model_validate(line) for line in lines],
    )


async def open_receipt(
    db: AsyncSession, warehouse_id: int, data: ReceiptCreate, actor_id: int
) -> ReceiptDetailRead:
    po = await get_po(db, warehouse_id, data.purchase_order_id, lock=True)
    if po.status not in ("ISSUED", "PARTIALLY_RECEIVED"):
        raise ConflictError(f"Cannot open receipt for PO in status {po.status}")

    loc = await get_location(db, warehouse_id, data.receiving_location_id)
    if loc.location_type != "RECEIVING" or not loc.is_active:
        raise BadRequestError("receiving_location_id must be an active RECEIVING location")

    code = await next_doc_code(db, warehouse_id, "RCV")
    rec = Receipt(
        warehouse_id=warehouse_id,
        purchase_order_id=po.id,
        receiving_location_id=loc.id,
        code=code,
        status="OPEN",
        note=data.note,
        created_by=actor_id,
    )
    db.add(rec)
    await db.flush()

    due_at = (
        datetime.combine(po.expected_date, datetime.min.time(), tzinfo=UTC)
        if po.expected_date
        else None
    )
    await create_work_order(
        db,
        warehouse_id=warehouse_id,
        work_type="RECEIVE",
        created_by=actor_id,
        receipt_id=rec.id,
        due_at=due_at,
        assigned_to=actor_id,
        auto_start=True,
    )
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="receipt",
        entity_id=rec.id,
        action="OPEN",
        warehouse_id=warehouse_id,
        to_status="OPEN",
    )
    return await get_receipt_detail(db, warehouse_id, rec.id)


async def receive_line(
    db: AsyncSession,
    warehouse_id: int,
    receipt_id: int,
    data: ReceiveLineRequest,
    actor_id: int,
) -> ReceiptLineRead:
    rec = await get_receipt(db, warehouse_id, receipt_id, lock=True)
    if rec.status != "OPEN":
        raise ConflictError(f"Cannot receive into receipt in status {rec.status}")

    po = await get_po(db, warehouse_id, rec.purchase_order_id, lock=True)
    po_line = (
        await db.execute(
            select(PurchaseOrderLine)
            .where(
                PurchaseOrderLine.id == data.po_line_id,
                PurchaseOrderLine.purchase_order_id == po.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if po_line is None:
        raise NotFoundError(f"PO line {data.po_line_id} not found on PO {po.code}")

    prod = await db.get(Product, po_line.product_id)
    if prod is None:
        raise NotFoundError("Product not found")

    base_qty = await convert_to_base_qty(db, prod.id, data.qty, data.uom_code)
    max_allowed = po_line.ordered_qty * (Decimal("1") + po_line.over_receipt_pct / Decimal("100"))
    if po_line.received_qty + base_qty > max_allowed:
        await create_exception_record(
            db,
            warehouse_id=warehouse_id,
            exception_type="OVER_RECEIPT",
            description=f"Over-receipt attempted on PO {po.code} line {po_line.line_no}",
            reported_by=actor_id,
            product_id=prod.id,
            location_id=rec.receiving_location_id,
            expected_qty=max_allowed - po_line.received_qty,
            actual_qty=base_qty,
        )
        raise ConflictError("Received quantity exceeds PO line over-receipt tolerance")

    lot_id: int | None = None
    if prod.requires_lot:
        if not data.lot_number:
            raise BadRequestError(f"Product {prod.sku} requires lot_number")
        if prod.requires_expiry and data.expiry_date is None:
            raise BadRequestError(f"Product {prod.sku} requires expiry_date")
        lot = await find_or_create_lot(
            db,
            product_id=prod.id,
            lot_number=data.lot_number,
            supplier_id=po.supplier_id,
            manufactured_date=data.manufactured_date,
            expiry_date=data.expiry_date,
        )
        lot_id = lot.id
    elif data.lot_number:
        lot = await find_or_create_lot(
            db,
            product_id=prod.id,
            lot_number=data.lot_number,
            supplier_id=po.supplier_id,
            manufactured_date=data.manufactured_date,
            expiry_date=data.expiry_date,
        )
        lot_id = lot.id

    rec_line = (
        await db.execute(
            select(ReceiptLine)
            .where(
                ReceiptLine.receipt_id == rec.id,
                ReceiptLine.po_line_id == po_line.id,
                ReceiptLine.lot_id.is_not_distinct_from(lot_id),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    if rec_line is None:
        qc_status = "PENDING" if prod.requires_qc else "NOT_REQUIRED"
        accepted_qty = Decimal("0") if prod.requires_qc else base_qty
        rec_line = ReceiptLine(
            warehouse_id=warehouse_id,
            receipt_id=rec.id,
            po_line_id=po_line.id,
            product_id=prod.id,
            lot_id=lot_id,
            received_qty=base_qty,
            accepted_qty=accepted_qty,
            rejected_qty=Decimal("0"),
            qc_status=qc_status,
            received_by=actor_id,
        )
        db.add(rec_line)
        await db.flush()
    else:
        if rec_line.qc_status in ("PASSED", "PARTIAL", "FAILED"):
            raise ConflictError("Cannot add quantity to an already QC-inspected receipt line")
        rec_line.received_qty += base_qty
        if rec_line.qc_status == "NOT_REQUIRED":
            rec_line.accepted_qty += base_qty

    stock_status = "QC_HOLD" if prod.requires_qc else "AVAILABLE"
    bal = await ensure_balance(
        db, warehouse_id, rec.receiving_location_id, prod.id, lot_id, stock_status
    )
    await post_ledger_entries(
        db,
        [
            LedgerEntryInput(
                balance_id=bal.id,
                warehouse_id=warehouse_id,
                location_id=rec.receiving_location_id,
                product_id=prod.id,
                lot_id=lot_id,
                stock_status=stock_status,
                qty_change=base_qty,
                movement_type="RECEIPT",
                source_type="RECEIPT_LINE",
                source_id=rec_line.id,
                source_code=rec.code,
                performed_by=actor_id,
            )
        ],
    )

    po_line.received_qty += base_qty
    await refresh_po_status(db, po)

    if prod.requires_qc:
        await ensure_open_work_order_for_receipt(db, warehouse_id, rec.id, "QC")
    else:
        putaway_wo = await ensure_open_work_order_for_receipt(db, warehouse_id, rec.id, "PUTAWAY")
        suggested = await suggest_putaway_location(db, warehouse_id, prod.id)
        await add_work_task(
            db,
            work_order=putaway_wo,
            source_balance_id=bal.id,
            to_location_id=suggested.id if suggested else None,
            expected_qty=base_qty,
            receipt_line_id=rec_line.id,
        )

    await db.flush()
    await db.refresh(rec_line)
    return ReceiptLineRead.model_validate(rec_line)


async def reverse_receipt_line(
    db: AsyncSession, warehouse_id: int, receipt_id: int, line_id: int, actor_id: int
) -> None:
    rec = await get_receipt(db, warehouse_id, receipt_id, lock=True)
    if rec.status != "OPEN":
        raise ConflictError("Can only reverse lines on an OPEN receipt")

    rec_line = (
        await db.execute(
            select(ReceiptLine)
            .where(ReceiptLine.receipt_id == rec.id, ReceiptLine.id == line_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if rec_line is None:
        raise NotFoundError(f"Receipt line {line_id} not found")
    if rec_line.qc_status in ("PASSED", "PARTIAL", "FAILED"):
        raise ConflictError("Cannot reverse a QC-inspected receipt line")

    open_tasks = (
        (
            await db.execute(
                select(WorkTask)
                .where(
                    WorkTask.receipt_line_id == rec_line.id,
                    WorkTask.status.in_(("PENDING", "SKIPPED")),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for t in open_tasks:
        await release_reservation(db, t.source_balance_id, t.expected_qty)
        t.status = "CANCELLED"

    stock_status = "QC_HOLD" if rec_line.qc_status == "PENDING" else "AVAILABLE"
    bal = await ensure_balance(
        db,
        warehouse_id,
        rec.receiving_location_id,
        rec_line.product_id,
        rec_line.lot_id,
        stock_status,
    )
    locked_bal = (
        await db.execute(select(StockBalance).where(StockBalance.id == bal.id).with_for_update())
    ).scalar_one()
    if locked_bal.on_hand_qty - locked_bal.reserved_qty < rec_line.received_qty:
        raise ConflictError("Receiving balance is reserved or already moved; cannot reverse")

    po = await get_po(db, warehouse_id, rec.purchase_order_id, lock=True)
    po_line = (
        await db.execute(
            select(PurchaseOrderLine)
            .where(PurchaseOrderLine.id == rec_line.po_line_id)
            .with_for_update()
        )
    ).scalar_one()

    await post_ledger_entries(
        db,
        [
            LedgerEntryInput(
                balance_id=locked_bal.id,
                warehouse_id=warehouse_id,
                location_id=rec.receiving_location_id,
                product_id=rec_line.product_id,
                lot_id=rec_line.lot_id,
                stock_status=stock_status,
                qty_change=-rec_line.received_qty,
                movement_type="RECEIPT",
                source_type="RECEIPT_LINE",
                source_id=rec_line.id,
                source_code=rec.code,
                reason_code="REVERSE",
                performed_by=actor_id,
            )
        ],
    )
    po_line.received_qty -= rec_line.received_qty
    await refresh_po_status(db, po)
    await db.delete(rec_line)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="receipt_line",
        entity_id=line_id,
        action="REVERSE",
        warehouse_id=warehouse_id,
    )


async def close_receipt(
    db: AsyncSession, warehouse_id: int, receipt_id: int, actor_id: int
) -> ReceiptDetailRead:
    rec = await get_receipt(db, warehouse_id, receipt_id, lock=True)
    if rec.status != "OPEN":
        raise ConflictError(f"Cannot close receipt in status {rec.status}")

    now = datetime.now(UTC)
    rec.status = "CLOSED"
    rec.closed_at = now

    has_open_exc = (
        await db.execute(
            select(func.count())
            .select_from(OperationException)
            .where(
                OperationException.warehouse_id == warehouse_id,
                OperationException.status == "OPEN",
                OperationException.receipt_line_id.in_(
                    select(ReceiptLine.id).where(ReceiptLine.receipt_id == rec.id)
                ),
            )
        )
    ).scalar_one()

    receive_wos = (
        (
            await db.execute(
                select(WorkOrder)
                .where(
                    WorkOrder.warehouse_id == warehouse_id,
                    WorkOrder.receipt_id == rec.id,
                    WorkOrder.work_type == "RECEIVE",
                    WorkOrder.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS")),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for wo in receive_wos:
        wo.requires_review = bool(int(has_open_exc) > 0)
        wo.completed_by = actor_id
        wo.completed_at = now
        if wo.started_at is None:
            wo.started_at = now
        if wo.assigned_to is None:
            wo.assigned_to = actor_id
            wo.assigned_by = actor_id
            wo.assigned_at = now
        wo.status = "PENDING_REVIEW" if wo.requires_review else "COMPLETED"

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="receipt",
        entity_id=rec.id,
        action="CLOSE",
        warehouse_id=warehouse_id,
        from_status="OPEN",
        to_status="CLOSED",
    )
    return await get_receipt_detail(db, warehouse_id, rec.id)


async def cancel_receipt(
    db: AsyncSession, warehouse_id: int, receipt_id: int, actor_id: int
) -> ReceiptDetailRead:
    rec = await get_receipt(db, warehouse_id, receipt_id, lock=True)
    if rec.status != "OPEN":
        raise ConflictError(f"Cannot cancel receipt in status {rec.status}")
    line_cnt = (
        await db.execute(
            select(func.count()).select_from(ReceiptLine).where(ReceiptLine.receipt_id == rec.id)
        )
    ).scalar_one()
    if int(line_cnt) > 0:
        raise ConflictError("Reverse all receipt lines before cancelling receipt")

    rec.status = "CANCELLED"
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="receipt",
        entity_id=rec.id,
        action="CANCEL",
        warehouse_id=warehouse_id,
        from_status="OPEN",
        to_status="CANCELLED",
    )
    return await get_receipt_detail(db, warehouse_id, rec.id)
