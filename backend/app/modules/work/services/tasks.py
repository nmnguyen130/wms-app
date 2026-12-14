from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.modules.audit.service import record_audit
from app.modules.inventory.models import StockBalance
from app.modules.inventory.services.ledger import (
    LedgerEntryInput,
    ensure_balance,
    post_ledger_entries,
    release_reservation,
    reserve_balance,
)
from app.modules.locations.service import get_location
from app.modules.work.models import WorkOrder, WorkTask
from app.modules.work.schemas import WorkTaskRead
from app.modules.work.services.exceptions import create_exception_record

_TASK_BASED_TYPES = frozenset({"PUTAWAY", "PICK", "MOVE", "REPLENISH"})


async def _get_locked_work_order(
    db: AsyncSession, warehouse_id: int, work_order_id: int
) -> WorkOrder:
    wo = (
        await db.execute(
            select(WorkOrder)
            .where(WorkOrder.warehouse_id == warehouse_id, WorkOrder.id == work_order_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if wo is None:
        raise NotFoundError(f"Work order {work_order_id} not found")
    return wo


async def add_work_task(
    db: AsyncSession,
    *,
    work_order: WorkOrder,
    source_balance_id: int,
    to_location_id: int | None,
    expected_qty: Decimal,
    receipt_line_id: int | None = None,
    sales_order_line_id: int | None = None,
    return_line_id: int | None = None,
) -> WorkTask:
    if work_order.work_type not in _TASK_BASED_TYPES:
        raise BadRequestError(f"Work order type {work_order.work_type} does not support tasks")

    locked_count = (
        await db.execute(
            text(
                """
                SELECT 1
                FROM stock_balances b
                JOIN cycle_count_lines c
                  ON c.location_id = b.location_id
                 AND c.product_id = b.product_id
                 AND c.lot_id IS NOT DISTINCT FROM b.lot_id
                 AND c.status <> 'ACCEPTED'
                WHERE b.id = :bal_id
                LIMIT 1
                """
            ),
            {"bal_id": source_balance_id},
        )
    ).scalar_one_or_none()
    if locked_count is not None:
        raise ConflictError(
            f"Source balance {source_balance_id} is locked by an active cycle count"
        )

    await reserve_balance(db, source_balance_id, expected_qty)
    max_line = (
        await db.execute(
            select(func.coalesce(func.max(WorkTask.line_no), 0)).where(
                WorkTask.work_order_id == work_order.id
            )
        )
    ).scalar_one()
    task = WorkTask(
        warehouse_id=work_order.warehouse_id,
        work_order_id=work_order.id,
        line_no=int(max_line) + 1,
        source_balance_id=source_balance_id,
        to_location_id=to_location_id,
        expected_qty=expected_qty,
        receipt_line_id=receipt_line_id,
        sales_order_line_id=sales_order_line_id,
        return_line_id=return_line_id,
    )
    db.add(task)
    await db.flush()
    return task


async def complete_task(
    db: AsyncSession,
    warehouse_id: int,
    task_id: int,
    actual_qty: Decimal,
    actual_to_location_id: int | None,
    actor_id: int,
) -> WorkTaskRead:
    task = (
        await db.execute(
            select(WorkTask)
            .where(WorkTask.warehouse_id == warehouse_id, WorkTask.id == task_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if task is None:
        raise NotFoundError(f"Work task {task_id} not found")
    if task.status != "PENDING":
        raise ConflictError(f"Cannot complete task in status {task.status}")

    wo = await _get_locked_work_order(db, warehouse_id, task.work_order_id)
    if wo.assigned_to is not None and wo.assigned_to != actor_id:
        raise ForbiddenError("Task belongs to a work order assigned to another user")

    if actual_qty > task.expected_qty:
        raise BadRequestError("actual_qty cannot exceed expected_qty")

    dest_loc_id = actual_to_location_id or task.to_location_id
    if dest_loc_id is None:
        raise BadRequestError("actual_to_location_id is required")
    dest_loc = await get_location(db, warehouse_id, dest_loc_id)
    if wo.work_type == "PUTAWAY" and dest_loc.location_type in ("RECEIVING", "STAGING"):
        raise BadRequestError("Putaway destination cannot be RECEIVING or STAGING")
    if not dest_loc.can_store_inventory:
        raise BadRequestError(f"Destination {dest_loc.code} cannot store inventory")

    src_bal = (
        await db.execute(
            select(StockBalance).where(StockBalance.id == task.source_balance_id).with_for_update()
        )
    ).scalar_one()

    now = datetime.now(UTC)
    if wo.status == "OPEN":
        wo.assigned_to = actor_id
        wo.assigned_by = actor_id
        wo.assigned_at = now
        wo.started_at = now
        wo.status = "IN_PROGRESS"
    elif wo.status == "ASSIGNED":
        wo.started_at = now
        wo.status = "IN_PROGRESS"

    # 1. Release expected_qty reservation BEFORE posting negative ledger row
    await release_reservation(db, src_bal.id, task.expected_qty)

    # 2. Move actual_qty from source to destination via stock_ledger
    if actual_qty > 0:
        dst_bal = await ensure_balance(
            db,
            warehouse_id,
            dest_loc.id,
            src_bal.product_id,
            src_bal.lot_id,
            src_bal.status,
        )
        await post_ledger_entries(
            db,
            [
                LedgerEntryInput(
                    balance_id=src_bal.id,
                    warehouse_id=warehouse_id,
                    location_id=src_bal.location_id,
                    product_id=src_bal.product_id,
                    lot_id=src_bal.lot_id,
                    stock_status=src_bal.status,
                    qty_change=-actual_qty,
                    movement_type=wo.work_type,
                    source_type="WORK_TASK",
                    source_id=task.id,
                    source_code=wo.code,
                    performed_by=actor_id,
                ),
                LedgerEntryInput(
                    balance_id=dst_bal.id,
                    warehouse_id=warehouse_id,
                    location_id=dest_loc.id,
                    product_id=src_bal.product_id,
                    lot_id=src_bal.lot_id,
                    stock_status=src_bal.status,
                    qty_change=actual_qty,
                    movement_type=wo.work_type,
                    source_type="WORK_TASK",
                    source_id=task.id,
                    source_code=wo.code,
                    performed_by=actor_id,
                ),
            ],
        )

    # 3. Update task state
    task.status = "COMPLETED"
    task.actual_qty = actual_qty
    task.actual_to_location_id = dest_loc.id
    task.executed_by = actor_id
    task.executed_at = now

    # 4. Update sales_order_lines & sales_orders if PICK
    if task.sales_order_line_id is not None:
        await db.execute(
            text(
                "UPDATE sales_order_lines "
                "SET reserved_qty = reserved_qty - :exp_q, picked_qty = picked_qty + :act_q "
                "WHERE id = :line_id"
            ),
            {"exp_q": task.expected_qty, "act_q": actual_qty, "line_id": task.sales_order_line_id},
        )
        if wo.sales_order_id is not None:
            await db.execute(
                text(
                    "UPDATE sales_orders SET status = 'PICKING', updated_at = now() "
                    "WHERE id = :so_id AND status = 'ALLOCATED'"
                ),
                {"so_id": wo.sales_order_id},
            )
            unpicked = (
                await db.execute(
                    text(
                        "SELECT count(*) FROM sales_order_lines "
                        "WHERE sales_order_id = :so_id "
                        "  AND (picked_qty + cancelled_qty < ordered_qty OR reserved_qty > 0)"
                    ),
                    {"so_id": wo.sales_order_id},
                )
            ).scalar_one()
            if int(unpicked) == 0:
                await db.execute(
                    text(
                        "UPDATE sales_orders SET status = 'PICKED', updated_at = now() "
                        "WHERE id = :so_id AND status IN ('ALLOCATED','PICKING')"
                    ),
                    {"so_id": wo.sales_order_id},
                )

    # 5. Short-pick exception if actual_qty < expected_qty
    if actual_qty < task.expected_qty:
        wo.requires_review = True
        await create_exception_record(
            db,
            warehouse_id=warehouse_id,
            exception_type="SHORT_PICK" if wo.work_type == "PICK" else "OTHER",
            description=(
                f"Task {task.line_no} of {wo.code} completed short "
                f"({actual_qty} < {task.expected_qty})"
            ),
            reported_by=actor_id,
            work_order_id=wo.id,
            work_task_id=task.id,
            product_id=src_bal.product_id,
            lot_id=src_bal.lot_id,
            location_id=src_bal.location_id,
            expected_qty=task.expected_qty,
            actual_qty=actual_qty,
        )

    # 6. Auto-finish work order if no PENDING tasks remain
    remaining_pending = (
        await db.execute(
            select(func.count())
            .select_from(WorkTask)
            .where(WorkTask.work_order_id == wo.id, WorkTask.status == "PENDING")
        )
    ).scalar_one()
    if int(remaining_pending) == 0:
        wo.completed_by = actor_id
        wo.completed_at = now
        wo.status = "PENDING_REVIEW" if wo.requires_review else "COMPLETED"

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="work_task",
        entity_id=task.id,
        action="COMPLETE",
        warehouse_id=warehouse_id,
        from_status="PENDING",
        to_status="COMPLETED",
        details={"actual_qty": str(actual_qty), "to_location_id": dest_loc.id},
    )
    await db.refresh(task)
    return WorkTaskRead.model_validate(task)


async def skip_task(
    db: AsyncSession, warehouse_id: int, task_id: int, skip_reason: str, actor_id: int
) -> WorkTaskRead:
    task = (
        await db.execute(
            select(WorkTask)
            .where(WorkTask.warehouse_id == warehouse_id, WorkTask.id == task_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if task is None:
        raise NotFoundError(f"Work task {task_id} not found")
    if task.status != "PENDING":
        raise ConflictError(f"Cannot skip task in status {task.status}")

    wo = await _get_locked_work_order(db, warehouse_id, task.work_order_id)
    src_bal = await db.get(StockBalance, task.source_balance_id)
    now = datetime.now(UTC)

    task.status = "SKIPPED"
    task.skip_reason = skip_reason.strip()
    task.executed_by = actor_id
    task.executed_at = now
    wo.requires_review = True
    if wo.status == "ASSIGNED":
        wo.status = "IN_PROGRESS"
        wo.started_at = now

    await create_exception_record(
        db,
        warehouse_id=warehouse_id,
        exception_type="LOCATION_EMPTY",
        description=f"Task {task.line_no} of {wo.code} skipped: {task.skip_reason}",
        reported_by=actor_id,
        work_order_id=wo.id,
        work_task_id=task.id,
        product_id=src_bal.product_id if src_bal else None,
        lot_id=src_bal.lot_id if src_bal else None,
        location_id=src_bal.location_id if src_bal else None,
        expected_qty=task.expected_qty,
        actual_qty=Decimal("0"),
    )
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="work_task",
        entity_id=task.id,
        action="SKIP",
        warehouse_id=warehouse_id,
        from_status="PENDING",
        to_status="SKIPPED",
        details={"skip_reason": task.skip_reason},
    )
    await db.refresh(task)
    return WorkTaskRead.model_validate(task)


async def retry_task(
    db: AsyncSession, warehouse_id: int, task_id: int, actor_id: int
) -> WorkTaskRead:
    task = (
        await db.execute(
            select(WorkTask)
            .where(WorkTask.warehouse_id == warehouse_id, WorkTask.id == task_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if task is None:
        raise NotFoundError(f"Work task {task_id} not found")
    if task.status != "SKIPPED":
        raise ConflictError("Only SKIPPED tasks can be retried")

    task.status = "PENDING"
    task.skip_reason = None
    task.executed_by = None
    task.executed_at = None
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="work_task",
        entity_id=task.id,
        action="RETRY",
        warehouse_id=warehouse_id,
        from_status="SKIPPED",
        to_status="PENDING",
    )
    await db.refresh(task)
    return WorkTaskRead.model_validate(task)


async def cancel_task(
    db: AsyncSession, warehouse_id: int, task_id: int, actor_id: int
) -> WorkTaskRead:
    task = (
        await db.execute(
            select(WorkTask)
            .where(WorkTask.warehouse_id == warehouse_id, WorkTask.id == task_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if task is None:
        raise NotFoundError(f"Work task {task_id} not found")
    if task.status not in ("PENDING", "SKIPPED"):
        raise ConflictError(f"Cannot cancel task in status {task.status}")

    prev = task.status
    await release_reservation(db, task.source_balance_id, task.expected_qty)
    if task.sales_order_line_id is not None:
        await db.execute(
            text(
                "UPDATE sales_order_lines SET reserved_qty = reserved_qty - :q WHERE id = :line_id"
            ),
            {"q": task.expected_qty, "line_id": task.sales_order_line_id},
        )
    task.status = "CANCELLED"
    task.skip_reason = None
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="work_task",
        entity_id=task.id,
        action="CANCEL",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="CANCELLED",
    )
    await db.refresh(task)
    return WorkTaskRead.model_validate(task)
