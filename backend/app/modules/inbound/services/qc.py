from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.inbound.models import ReceiptLine
from app.modules.inbound.schemas import QcInspectRequest, ReceiptLineRead
from app.modules.inbound.services.receipts import (
    ensure_open_work_order_for_receipt,
    get_receipt,
)
from app.modules.inventory.services import (
    LedgerEntryInput,
    ensure_balance,
    post_ledger_entries,
)
from app.modules.locations.service import suggest_putaway_location
from app.modules.work.models import WorkOrder
from app.modules.work.services import add_work_task, create_exception_record


async def list_pending_qc(
    db: AsyncSession, warehouse_id: int, params: PageParams
) -> Page[ReceiptLineRead]:
    stmt = select(ReceiptLine).where(
        ReceiptLine.warehouse_id == warehouse_id,
        ReceiptLine.qc_status == "PENDING",
    )
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(ReceiptLine.id.asc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([ReceiptLineRead.model_validate(r) for r in rows], total, params)


async def inspect_receipt_line(
    db: AsyncSession,
    warehouse_id: int,
    receipt_id: int,
    line_id: int,
    data: QcInspectRequest,
    actor_id: int,
) -> ReceiptLineRead:
    rec = await get_receipt(db, warehouse_id, receipt_id)
    rec_line = (
        await db.execute(
            select(ReceiptLine)
            .where(
                ReceiptLine.warehouse_id == warehouse_id,
                ReceiptLine.receipt_id == rec.id,
                ReceiptLine.id == line_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if rec_line is None:
        raise NotFoundError(f"Receipt line {line_id} not found")
    if rec_line.qc_status != "PENDING":
        raise ConflictError(f"Receipt line is in qc_status {rec_line.qc_status}, not PENDING")
    if data.accepted_qty + data.rejected_qty != rec_line.received_qty:
        raise BadRequestError("accepted_qty + rejected_qty must equal received_qty")

    now = datetime.now(UTC)
    if data.rejected_qty == 0:
        qc_status = "PASSED"
    elif data.accepted_qty == 0:
        qc_status = "FAILED"
    else:
        qc_status = "PARTIAL"

    qc_hold_bal = await ensure_balance(
        db,
        warehouse_id,
        rec.receiving_location_id,
        rec_line.product_id,
        rec_line.lot_id,
        "QC_HOLD",
    )
    entries: list[LedgerEntryInput] = []

    if data.accepted_qty > 0:
        avail_bal = await ensure_balance(
            db,
            warehouse_id,
            rec.receiving_location_id,
            rec_line.product_id,
            rec_line.lot_id,
            "AVAILABLE",
        )
        entries.extend(
            [
                LedgerEntryInput(
                    balance_id=qc_hold_bal.id,
                    warehouse_id=warehouse_id,
                    location_id=rec.receiving_location_id,
                    product_id=rec_line.product_id,
                    lot_id=rec_line.lot_id,
                    stock_status="QC_HOLD",
                    qty_change=-data.accepted_qty,
                    movement_type="QC_ACCEPT",
                    source_type="RECEIPT_LINE",
                    source_id=rec_line.id,
                    source_code=rec.code,
                    performed_by=actor_id,
                ),
                LedgerEntryInput(
                    balance_id=avail_bal.id,
                    warehouse_id=warehouse_id,
                    location_id=rec.receiving_location_id,
                    product_id=rec_line.product_id,
                    lot_id=rec_line.lot_id,
                    stock_status="AVAILABLE",
                    qty_change=data.accepted_qty,
                    movement_type="QC_ACCEPT",
                    source_type="RECEIPT_LINE",
                    source_id=rec_line.id,
                    source_code=rec.code,
                    performed_by=actor_id,
                ),
            ]
        )

    if data.rejected_qty > 0:
        quar_bal = await ensure_balance(
            db,
            warehouse_id,
            rec.receiving_location_id,
            rec_line.product_id,
            rec_line.lot_id,
            "QUARANTINE",
        )
        entries.extend(
            [
                LedgerEntryInput(
                    balance_id=qc_hold_bal.id,
                    warehouse_id=warehouse_id,
                    location_id=rec.receiving_location_id,
                    product_id=rec_line.product_id,
                    lot_id=rec_line.lot_id,
                    stock_status="QC_HOLD",
                    qty_change=-data.rejected_qty,
                    movement_type="QC_REJECT",
                    source_type="RECEIPT_LINE",
                    source_id=rec_line.id,
                    source_code=rec.code,
                    reason_code=data.reject_reason,
                    performed_by=actor_id,
                ),
                LedgerEntryInput(
                    balance_id=quar_bal.id,
                    warehouse_id=warehouse_id,
                    location_id=rec.receiving_location_id,
                    product_id=rec_line.product_id,
                    lot_id=rec_line.lot_id,
                    stock_status="QUARANTINE",
                    qty_change=data.rejected_qty,
                    movement_type="QC_REJECT",
                    source_type="RECEIPT_LINE",
                    source_id=rec_line.id,
                    source_code=rec.code,
                    reason_code=data.reject_reason,
                    performed_by=actor_id,
                ),
            ]
        )

    await post_ledger_entries(db, entries)

    rec_line.accepted_qty = data.accepted_qty
    rec_line.rejected_qty = data.rejected_qty
    rec_line.qc_status = qc_status
    rec_line.reject_reason = data.reject_reason
    rec_line.qc_note = data.qc_note
    rec_line.inspected_by = actor_id
    rec_line.inspected_at = now
    await db.flush()

    if data.accepted_qty > 0:
        putaway_wo = await ensure_open_work_order_for_receipt(db, warehouse_id, rec.id, "PUTAWAY")
        suggested = await suggest_putaway_location(db, warehouse_id, rec_line.product_id)
        await add_work_task(
            db,
            work_order=putaway_wo,
            source_balance_id=avail_bal.id,
            to_location_id=suggested.id if suggested else None,
            expected_qty=data.accepted_qty,
            receipt_line_id=rec_line.id,
        )

    if data.rejected_qty > 0:
        await create_exception_record(
            db,
            warehouse_id=warehouse_id,
            exception_type="QC_FAILED",
            description=(
                f"QC rejected {data.rejected_qty} on receipt {rec.code}: {data.reject_reason}"
            ),
            reported_by=actor_id,
            receipt_line_id=rec_line.id,
            product_id=rec_line.product_id,
            lot_id=rec_line.lot_id,
            location_id=rec.receiving_location_id,
            expected_qty=rec_line.received_qty,
            actual_qty=data.accepted_qty,
        )

    pending_cnt = (
        await db.execute(
            select(func.count())
            .select_from(ReceiptLine)
            .where(ReceiptLine.receipt_id == rec.id, ReceiptLine.qc_status == "PENDING")
        )
    ).scalar_one()
    if int(pending_cnt) == 0:
        qc_wos = (
            (
                await db.execute(
                    select(WorkOrder)
                    .where(
                        WorkOrder.warehouse_id == warehouse_id,
                        WorkOrder.receipt_id == rec.id,
                        WorkOrder.work_type == "QC",
                        WorkOrder.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS")),
                    )
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        for wo in qc_wos:
            wo.completed_by = actor_id
            wo.completed_at = now
            if wo.started_at is None:
                wo.started_at = now
            if wo.assigned_to is None:
                wo.assigned_to = actor_id
                wo.assigned_by = actor_id
                wo.assigned_at = now
            wo.status = "COMPLETED"

    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="receipt_line",
        entity_id=rec_line.id,
        action="QC_INSPECT",
        warehouse_id=warehouse_id,
        from_status="PENDING",
        to_status=qc_status,
    )
    await db.refresh(rec_line)
    return ReceiptLineRead.model_validate(rec_line)
