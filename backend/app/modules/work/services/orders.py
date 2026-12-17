from datetime import UTC, datetime

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.auth.service import load_user_warehouse_roles
from app.modules.inventory.services.ledger import ensure_balance, release_reservation
from app.modules.locations.service import get_location
from app.modules.warehouses.service import get_warehouse, next_doc_code
from app.modules.work.models import OperationException, WorkOrder, WorkTask
from app.modules.work.schemas import (
    MoveWorkOrderCreate,
    OperationExceptionRead,
    UserWorkloadRead,
    WorkOrderDetailRead,
    WorkOrderRead,
    WorkOrderUpdate,
    WorkTaskRead,
)
from app.modules.work.services.tasks import add_work_task
from app.security.rbac import (
    Principal,
    WarehouseRole,
    enforce_distinct_actor,
)

_TASK_BASED_TYPES = frozenset({"PUTAWAY", "PICK", "MOVE", "REPLENISH"})

_REQUIRED_ROLE_BY_TYPE: dict[str, frozenset[WarehouseRole]] = {
    "RECEIVE": frozenset(
        {WarehouseRole.OPERATOR, WarehouseRole.SUPERVISOR, WarehouseRole.WAREHOUSE_MANAGER}
    ),
    "QC": frozenset({WarehouseRole.QC_INSPECTOR, WarehouseRole.WAREHOUSE_MANAGER}),
    "PUTAWAY": frozenset({WarehouseRole.OPERATOR}),
    "PICK": frozenset({WarehouseRole.OPERATOR}),
    "PACK": frozenset({WarehouseRole.OPERATOR}),
    "DISPATCH": frozenset({WarehouseRole.OPERATOR}),
    "MOVE": frozenset({WarehouseRole.OPERATOR}),
    "REPLENISH": frozenset({WarehouseRole.OPERATOR}),
    "COUNT": frozenset({WarehouseRole.OPERATOR, WarehouseRole.INVENTORY_CONTROLLER}),
}


async def create_work_order(
    db: AsyncSession,
    *,
    warehouse_id: int,
    work_type: str,
    created_by: int,
    priority: int = 5,
    receipt_id: int | None = None,
    sales_order_id: int | None = None,
    shipment_id: int | None = None,
    return_order_id: int | None = None,
    cycle_count_id: int | None = None,
    due_at: datetime | None = None,
    assigned_to: int | None = None,
    auto_start: bool = False,
    requires_review: bool = False,
    note: str | None = None,
) -> WorkOrder:
    code = await next_doc_code(db, warehouse_id, "WO")
    now = datetime.now(UTC)
    status = "OPEN"
    assigned_by = None
    assigned_at = None
    started_at = None
    if assigned_to is not None:
        assigned_by = created_by
        assigned_at = now
        if auto_start:
            status = "IN_PROGRESS"
            started_at = now
        else:
            status = "ASSIGNED"

    wo = WorkOrder(
        warehouse_id=warehouse_id,
        code=code,
        work_type=work_type,
        status=status,
        priority=priority,
        receipt_id=receipt_id,
        sales_order_id=sales_order_id,
        shipment_id=shipment_id,
        return_order_id=return_order_id,
        cycle_count_id=cycle_count_id,
        requires_review=requires_review,
        created_by=created_by,
        assigned_to=assigned_to,
        assigned_by=assigned_by,
        assigned_at=assigned_at,
        started_at=started_at,
        due_at=due_at,
        note=note,
    )
    db.add(wo)
    await db.flush()
    return wo


async def get_work_order(
    db: AsyncSession, warehouse_id: int, work_order_id: int, *, lock: bool = False
) -> WorkOrder:
    stmt = select(WorkOrder).where(
        WorkOrder.warehouse_id == warehouse_id,
        WorkOrder.id == work_order_id,
    )
    if lock:
        stmt = stmt.with_for_update()
    wo = (await db.execute(stmt)).scalar_one_or_none()
    if wo is None:
        raise NotFoundError(f"Work order {work_order_id} not found")
    return wo


async def get_work_order_detail(
    db: AsyncSession, warehouse_id: int, work_order_id: int
) -> WorkOrderDetailRead:
    wo = await get_work_order(db, warehouse_id, work_order_id)
    tasks = (
        (
            await db.execute(
                select(WorkTask)
                .where(WorkTask.work_order_id == wo.id)
                .order_by(WorkTask.line_no.asc())
            )
        )
        .scalars()
        .all()
    )
    exceptions = (
        (
            await db.execute(
                select(OperationException)
                .where(OperationException.work_order_id == wo.id)
                .order_by(OperationException.id.desc())
            )
        )
        .scalars()
        .all()
    )
    base = WorkOrderRead.model_validate(wo)
    return WorkOrderDetailRead(
        **base.model_dump(),
        tasks=[WorkTaskRead.model_validate(t) for t in tasks],
        exceptions=[OperationExceptionRead.model_validate(e) for e in exceptions],
    )


async def list_work_orders(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    work_type: str | None = None,
    status: str | None = None,
    assigned_to: int | None = None,
    priority: int | None = None,
    overdue_only: bool = False,
    receipt_id: int | None = None,
    sales_order_id: int | None = None,
    shipment_id: int | None = None,
    return_order_id: int | None = None,
    cycle_count_id: int | None = None,
) -> Page[WorkOrderRead]:
    stmt = select(WorkOrder).where(WorkOrder.warehouse_id == warehouse_id)
    if work_type is not None:
        stmt = stmt.where(WorkOrder.work_type == work_type)
    if status is not None:
        stmt = stmt.where(WorkOrder.status == status)
    if assigned_to is not None:
        stmt = stmt.where(WorkOrder.assigned_to == assigned_to)
    if priority is not None:
        stmt = stmt.where(WorkOrder.priority == priority)
    if overdue_only:
        stmt = stmt.where(
            WorkOrder.due_at < func.now(),
            WorkOrder.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS", "PENDING_REVIEW")),
        )
    if receipt_id is not None:
        stmt = stmt.where(WorkOrder.receipt_id == receipt_id)
    if sales_order_id is not None:
        stmt = stmt.where(WorkOrder.sales_order_id == sales_order_id)
    if shipment_id is not None:
        stmt = stmt.where(WorkOrder.shipment_id == shipment_id)
    if return_order_id is not None:
        stmt = stmt.where(WorkOrder.return_order_id == return_order_id)
    if cycle_count_id is not None:
        stmt = stmt.where(WorkOrder.cycle_count_id == cycle_count_id)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(
                    WorkOrder.priority.asc(),
                    WorkOrder.due_at.asc().nulls_last(),
                    WorkOrder.id.asc(),
                )
                .offset(params.offset)
                .limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([WorkOrderRead.model_validate(r) for r in rows], total, params)


async def list_my_work(
    db: AsyncSession, warehouse_id: int, user_id: int, params: PageParams
) -> Page[WorkOrderRead]:
    stmt = select(WorkOrder).where(
        WorkOrder.warehouse_id == warehouse_id,
        WorkOrder.assigned_to == user_id,
        WorkOrder.status.in_(("ASSIGNED", "IN_PROGRESS")),
    )
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(
                    WorkOrder.priority.asc(),
                    WorkOrder.due_at.asc().nulls_last(),
                    WorkOrder.id.asc(),
                )
                .offset(params.offset)
                .limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([WorkOrderRead.model_validate(r) for r in rows], total, params)


async def get_workload(db: AsyncSession, warehouse_id: int) -> list[UserWorkloadRead]:
    rows = (
        await db.execute(
            text(
                "SELECT warehouse_id, user_id, assigned_orders, in_progress_orders, "
                "overdue_orders, pending_tasks "
                "FROM v_user_workload WHERE warehouse_id = :wh ORDER BY user_id ASC"
            ),
            {"wh": warehouse_id},
        )
    ).all()
    return [
        UserWorkloadRead(
            warehouse_id=r.warehouse_id,
            user_id=r.user_id,
            assigned_orders=int(r.assigned_orders),
            in_progress_orders=int(r.in_progress_orders),
            overdue_orders=int(r.overdue_orders),
            pending_tasks=int(r.pending_tasks),
        )
        for r in rows
    ]


async def create_move_work_order(
    db: AsyncSession, warehouse_id: int, data: MoveWorkOrderCreate, actor_id: int
) -> WorkOrderDetailRead:
    wo = await create_work_order(
        db,
        warehouse_id=warehouse_id,
        work_type="MOVE",
        created_by=actor_id,
        priority=data.priority,
        due_at=data.due_at,
        note=data.note,
    )
    for item in data.tasks:
        src_loc = await get_location(db, warehouse_id, item.source_location_id)
        dst_loc = await get_location(db, warehouse_id, item.to_location_id)
        if src_loc.id == dst_loc.id:
            raise BadRequestError("Source and destination locations must differ")
        if src_loc.location_type == "STAGING" and not data.is_order_putback:
            raise BadRequestError("MOVE from STAGING is only allowed for order put-back")
        if not dst_loc.can_store_inventory:
            raise BadRequestError(f"Destination {dst_loc.code} cannot store inventory")

        bal = await ensure_balance(
            db, warehouse_id, item.source_location_id, item.product_id, item.lot_id, "AVAILABLE"
        )
        await add_work_task(
            db,
            work_order=wo,
            source_balance_id=bal.id,
            to_location_id=item.to_location_id,
            expected_qty=item.qty,
        )

    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="work_order",
        entity_id=wo.id,
        action="CREATE",
        warehouse_id=warehouse_id,
        to_status="OPEN",
        details={"work_type": "MOVE"},
    )
    return await get_work_order_detail(db, warehouse_id, wo.id)


async def claim_next_work_order(
    db: AsyncSession, warehouse_id: int, principal: Principal
) -> WorkOrderDetailRead:
    wh = await get_warehouse(db, warehouse_id)
    if not wh.allows_self_assignment:
        raise ForbiddenError("Self-assignment is disabled in this warehouse")

    user_roles = principal.warehouse_roles.get(warehouse_id, frozenset())
    allowed_types = [
        wt for wt, req_roles in _REQUIRED_ROLE_BY_TYPE.items() if user_roles & req_roles
    ]
    if not allowed_types:
        raise ForbiddenError("No claimable work types for your warehouse roles")

    claimed_id = (
        await db.execute(
            text(
                """
                UPDATE work_orders
                SET status = 'ASSIGNED',
                    assigned_to = :me,
                    assigned_by = :me,
                    assigned_at = now(),
                    updated_at = now()
                WHERE id = (
                  SELECT id FROM work_orders
                  WHERE warehouse_id = :wh
                    AND status = 'OPEN'
                    AND work_type = ANY(:allowed_types)
                  ORDER BY priority ASC, due_at ASC NULLS LAST, id ASC
                  FOR UPDATE SKIP LOCKED
                  LIMIT 1
                )
                RETURNING id
                """
            ),
            {"me": principal.id, "wh": warehouse_id, "allowed_types": allowed_types},
        )
    ).scalar_one_or_none()

    if claimed_id is None:
        raise NotFoundError("No claimable OPEN work orders available")

    await record_audit(
        db,
        actor_id=principal.id,
        entity_type="work_order",
        entity_id=int(claimed_id),
        action="CLAIM",
        warehouse_id=warehouse_id,
        from_status="OPEN",
        to_status="ASSIGNED",
    )
    return await get_work_order_detail(db, warehouse_id, int(claimed_id))


async def update_work_order(
    db: AsyncSession,
    warehouse_id: int,
    work_order_id: int,
    data: WorkOrderUpdate,
    actor_id: int,
) -> WorkOrderDetailRead:
    wo = await get_work_order(db, warehouse_id, work_order_id, lock=True)
    if wo.status in ("COMPLETED", "CANCELLED"):
        raise ConflictError(f"Cannot update work order in status {wo.status}")
    if data.priority is not None:
        wo.priority = data.priority
    if data.due_at is not None:
        wo.due_at = data.due_at
    if data.note is not None:
        wo.note = data.note
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="work_order",
        entity_id=wo.id,
        action="UPDATE",
        warehouse_id=warehouse_id,
    )
    return await get_work_order_detail(db, warehouse_id, wo.id)


async def assign_work_order(
    db: AsyncSession,
    warehouse_id: int,
    work_order_id: int,
    assignee_id: int,
    reason: str | None,
    actor_id: int,
) -> WorkOrderDetailRead:
    wo = await get_work_order(db, warehouse_id, work_order_id, lock=True)
    if wo.status not in ("OPEN", "ASSIGNED", "IN_PROGRESS"):
        raise ConflictError(f"Cannot assign work order in status {wo.status}")

    assignee_roles = (await load_user_warehouse_roles(db, assignee_id)).get(
        warehouse_id, frozenset()
    )
    req_roles = _REQUIRED_ROLE_BY_TYPE.get(wo.work_type, frozenset())
    if not (assignee_roles & req_roles):
        raise BadRequestError(
            f"User {assignee_id} lacks required role for work_type {wo.work_type}"
        )
    if (
        assignee_id == actor_id
        and WarehouseRole.OPERATOR not in assignee_roles
        and wo.work_type in _TASK_BASED_TYPES
    ):
        raise ForbiddenError(
            "Planner may assign task work to self only if holding OPERATOR role (SD6)"
        )

    prev_assignee = wo.assigned_to
    prev_status = wo.status
    wo.assigned_to = assignee_id
    wo.assigned_by = actor_id
    wo.assigned_at = datetime.now(UTC)
    if wo.status == "OPEN":
        wo.status = "ASSIGNED"

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="work_order",
        entity_id=wo.id,
        action="REASSIGN" if prev_assignee is not None else "ASSIGN",
        warehouse_id=warehouse_id,
        from_status=prev_status,
        to_status=wo.status,
        details={"from_user": prev_assignee, "to_user": assignee_id, "reason": reason},
    )
    return await get_work_order_detail(db, warehouse_id, wo.id)


async def unassign_work_order(
    db: AsyncSession, warehouse_id: int, work_order_id: int, actor_id: int
) -> WorkOrderDetailRead:
    wo = await get_work_order(db, warehouse_id, work_order_id, lock=True)
    if wo.status != "ASSIGNED":
        raise ConflictError("Only ASSIGNED work orders can be unassigned")
    prev = wo.assigned_to
    wo.status = "OPEN"
    wo.assigned_to = None
    wo.assigned_by = None
    wo.assigned_at = None
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="work_order",
        entity_id=wo.id,
        action="UNASSIGN",
        warehouse_id=warehouse_id,
        from_status="ASSIGNED",
        to_status="OPEN",
        details={"previous_assignee": prev},
    )
    return await get_work_order_detail(db, warehouse_id, wo.id)


async def start_work_order(
    db: AsyncSession, warehouse_id: int, work_order_id: int, actor_id: int
) -> WorkOrderDetailRead:
    wo = await get_work_order(db, warehouse_id, work_order_id, lock=True)
    if wo.status != "ASSIGNED":
        raise ConflictError(f"Cannot start work order in status {wo.status}")
    if wo.assigned_to != actor_id:
        raise ForbiddenError("Only the assigned user can start this work order")
    wo.status = "IN_PROGRESS"
    wo.started_at = datetime.now(UTC)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="work_order",
        entity_id=wo.id,
        action="START",
        warehouse_id=warehouse_id,
        from_status="ASSIGNED",
        to_status="IN_PROGRESS",
    )
    return await get_work_order_detail(db, warehouse_id, wo.id)


async def complete_work_order(
    db: AsyncSession, warehouse_id: int, work_order_id: int, actor_id: int
) -> WorkOrderDetailRead:
    wo = await get_work_order(db, warehouse_id, work_order_id, lock=True)
    if wo.status not in ("ASSIGNED", "IN_PROGRESS"):
        raise ConflictError(f"Cannot complete work order in status {wo.status}")
    if wo.assigned_to is not None and wo.assigned_to != actor_id:
        raise ForbiddenError("Only the assignee can complete this work order")

    pending_tasks = (
        await db.execute(
            select(func.count())
            .select_from(WorkTask)
            .where(WorkTask.work_order_id == wo.id, WorkTask.status == "PENDING")
        )
    ).scalar_one()
    if int(pending_tasks) > 0:
        raise ConflictError("Cannot complete work order while PENDING tasks remain")

    now = datetime.now(UTC)
    prev = wo.status
    if wo.started_at is None:
        wo.started_at = now
    wo.completed_by = actor_id
    wo.completed_at = now
    wo.status = "PENDING_REVIEW" if wo.requires_review else "COMPLETED"
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="work_order",
        entity_id=wo.id,
        action="COMPLETE",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status=wo.status,
    )
    return await get_work_order_detail(db, warehouse_id, wo.id)


async def review_work_order(
    db: AsyncSession,
    warehouse_id: int,
    work_order_id: int,
    approve: bool,
    note: str | None,
    actor_id: int,
) -> WorkOrderDetailRead:
    wo = await get_work_order(db, warehouse_id, work_order_id, lock=True)
    if wo.status != "PENDING_REVIEW":
        raise ConflictError("Only PENDING_REVIEW work orders can be reviewed")

    enforce_distinct_actor(actor_id, wo.completed_by, "Reviewer cannot be completer (SD1)")
    executors = (
        (
            await db.execute(
                select(WorkTask.executed_by)
                .where(WorkTask.work_order_id == wo.id, WorkTask.executed_by.is_not(None))
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    if actor_id in executors:
        raise ForbiddenError("Reviewer cannot have executed any task in this work order (SD1)")

    now = datetime.now(UTC)
    if approve:
        wo.reviewed_by = actor_id
        wo.reviewed_at = now
        wo.status = "COMPLETED"
        if note:
            wo.note = note
    else:
        if wo.work_type in _TASK_BASED_TYPES:
            raise BadRequestError("Rework is only supported for document-driven work orders")
        wo.status = "IN_PROGRESS"
        wo.completed_by = None
        wo.completed_at = None
        if note:
            wo.note = note

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="work_order",
        entity_id=wo.id,
        action="REVIEW_APPROVE" if approve else "REVIEW_REWORK",
        warehouse_id=warehouse_id,
        from_status="PENDING_REVIEW",
        to_status=wo.status,
        details={"note": note},
    )
    return await get_work_order_detail(db, warehouse_id, wo.id)


async def _cancel_open_tasks_for_order(db: AsyncSession, wo: WorkOrder) -> None:
    tasks = (
        (
            await db.execute(
                select(WorkTask)
                .where(WorkTask.work_order_id == wo.id, WorkTask.status.in_(("PENDING", "SKIPPED")))
                .order_by(WorkTask.id.asc())
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for t in tasks:
        await release_reservation(db, t.source_balance_id, t.expected_qty)
        if t.sales_order_line_id is not None:
            await db.execute(
                text(
                    "UPDATE sales_order_lines SET reserved_qty = reserved_qty - :q "
                    "WHERE id = :line_id"
                ),
                {"q": t.expected_qty, "line_id": t.sales_order_line_id},
            )
        t.status = "CANCELLED"


async def cancel_work_order(
    db: AsyncSession, warehouse_id: int, work_order_id: int, reason: str, actor_id: int
) -> WorkOrderDetailRead:
    wo = await get_work_order(db, warehouse_id, work_order_id, lock=True)
    if wo.status not in ("OPEN", "ASSIGNED", "IN_PROGRESS"):
        raise ConflictError(f"Cannot cancel work order in status {wo.status}")

    completed_cnt = (
        await db.execute(
            select(func.count())
            .select_from(WorkTask)
            .where(WorkTask.work_order_id == wo.id, WorkTask.status == "COMPLETED")
        )
    ).scalar_one()
    if int(completed_cnt) > 0:
        raise ConflictError("Work order has completed tasks; use close-short instead")

    await _cancel_open_tasks_for_order(db, wo)
    prev = wo.status
    wo.status = "CANCELLED"
    wo.cancelled_at = datetime.now(UTC)
    wo.cancel_reason = reason.strip()
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="work_order",
        entity_id=wo.id,
        action="CANCEL",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="CANCELLED",
        details={"reason": wo.cancel_reason},
    )
    return await get_work_order_detail(db, warehouse_id, wo.id)


async def close_short_work_order(
    db: AsyncSession, warehouse_id: int, work_order_id: int, reason: str, actor_id: int
) -> WorkOrderDetailRead:
    wo = await get_work_order(db, warehouse_id, work_order_id, lock=True)
    if wo.status != "IN_PROGRESS":
        raise ConflictError("Only IN_PROGRESS work orders can be closed short")

    await _cancel_open_tasks_for_order(db, wo)
    now = datetime.now(UTC)
    wo.completed_by = actor_id
    wo.completed_at = now
    wo.status = "PENDING_REVIEW" if wo.requires_review else "COMPLETED"
    wo.note = f"{wo.note}\nClosed short: {reason}".strip() if wo.note else f"Closed short: {reason}"
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="work_order",
        entity_id=wo.id,
        action="CLOSE_SHORT",
        warehouse_id=warehouse_id,
        from_status="IN_PROGRESS",
        to_status=wo.status,
        details={"reason": reason},
    )
    return await get_work_order_detail(db, warehouse_id, wo.id)
