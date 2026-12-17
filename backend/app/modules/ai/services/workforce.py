from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.ai.schemas import AssigneeRecommendation, SeverityLevel, WorkSlaRiskItem
from app.modules.auth.models import User, UserWarehouseRole
from app.modules.work.models import WorkOrder, WorkTask
from app.modules.work.services.orders import _REQUIRED_ROLE_BY_TYPE

_DEFAULT_MINUTES_PER_TASK = 3.5
_DEFAULT_DOC_MINUTES = 15.0
_RISK_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}


async def get_work_sla_risks(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    work_type: str | None = None,
    min_risk: SeverityLevel = "MEDIUM",
) -> Page[WorkSlaRiskItem]:
    now = datetime.now(UTC)
    stmt = select(WorkOrder).where(
        WorkOrder.warehouse_id == warehouse_id,
        WorkOrder.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS")),
        WorkOrder.due_at.is_not(None),
    )
    if work_type is not None:
        stmt = stmt.where(WorkOrder.work_type == work_type)

    orders = list((await db.execute(stmt)).scalars().all())
    if not orders:
        return paginate([], 0, params)

    wo_ids = [o.id for o in orders]
    pending_rows = (
        await db.execute(
            select(WorkTask.work_order_id, func.count(WorkTask.id))
            .where(WorkTask.work_order_id.in_(wo_ids), WorkTask.status == "PENDING")
            .group_by(WorkTask.work_order_id)
        )
    ).all()
    pending_map = {r[0]: int(r[1]) for r in pending_rows}

    min_rank = _RISK_ORDER[min_risk]
    items: list[WorkSlaRiskItem] = []

    for o in orders:
        assert o.due_at is not None
        pending_tasks = pending_map.get(o.id, 0)
        est_minutes = (
            pending_tasks * _DEFAULT_MINUTES_PER_TASK if pending_tasks > 0 else _DEFAULT_DOC_MINUTES
        )
        if o.status == "OPEN":
            est_minutes += 10.0  # queue pickup buffer

        predicted_completion = now + timedelta(minutes=est_minutes)
        minutes_until_due = (o.due_at - now).total_seconds() / 60.0

        if minutes_until_due <= 0:
            prob = 0.99
        else:
            ratio = est_minutes / max(1.0, minutes_until_due)
            prob = round(min(0.98, max(0.05, ratio * 0.75)), 2)

        if minutes_until_due <= 0 or prob >= 0.85:
            risk: SeverityLevel = "CRITICAL"
            action = "ESCALATE_PRIORITY"
        elif prob >= 0.65:
            risk = "HIGH"
            action = "REASSIGN" if o.status == "OPEN" else "SPLIT_HELP"
        elif prob >= 0.40:
            risk = "MEDIUM"
            action = "REASSIGN" if o.status == "OPEN" else "ON_TRACK"
        else:
            risk = "LOW"
            action = "ON_TRACK"

        if _RISK_ORDER[risk] > min_rank:
            continue

        items.append(
            WorkSlaRiskItem(
                work_order_id=o.id,
                code=o.code,
                work_type=o.work_type,
                status=o.status,
                priority=o.priority,
                due_at=o.due_at,
                pending_tasks=pending_tasks,
                estimated_minutes_remaining=round(est_minutes, 1),
                predicted_completion_at=predicted_completion,
                breach_probability=prob,
                risk_level=risk,
                recommended_action=action,
            )
        )

    items.sort(key=lambda x: (-x.breach_probability, x.due_at, x.work_order_id))
    return paginate(items[params.offset : params.offset + params.limit], len(items), params)


async def recommend_work_order_assignee(
    db: AsyncSession,
    warehouse_id: int,
    work_order_id: int,
) -> list[AssigneeRecommendation]:
    wo = (
        await db.execute(
            select(WorkOrder).where(
                WorkOrder.warehouse_id == warehouse_id, WorkOrder.id == work_order_id
            )
        )
    ).scalar_one_or_none()
    if wo is None:
        raise NotFoundError(f"Work order {work_order_id} not found")

    required_roles = _REQUIRED_ROLE_BY_TYPE.get(wo.work_type, frozenset())
    role_values = [r.value for r in required_roles]

    candidates = (
        await db.execute(
            select(User.id, User.full_name)
            .join(UserWarehouseRole, UserWarehouseRole.user_id == User.id)
            .where(
                UserWarehouseRole.warehouse_id == warehouse_id,
                UserWarehouseRole.role.in_(role_values),
                User.is_active.is_(True),
                User.is_service_account.is_(False),
            )
            .distinct()
        )
    ).all()
    if not candidates:
        return []

    user_ids = [c[0] for c in candidates]
    active_orders_rows = (
        await db.execute(
            select(WorkOrder.assigned_to, func.count(WorkOrder.id))
            .where(
                WorkOrder.warehouse_id == warehouse_id,
                WorkOrder.assigned_to.in_(user_ids),
                WorkOrder.status.in_(("ASSIGNED", "IN_PROGRESS")),
            )
            .group_by(WorkOrder.assigned_to)
        )
    ).all()
    active_orders_map = {r[0]: int(r[1]) for r in active_orders_rows}

    pending_tasks_rows = (
        await db.execute(
            select(WorkOrder.assigned_to, func.count(WorkTask.id))
            .join(WorkTask, WorkTask.work_order_id == WorkOrder.id)
            .where(
                WorkOrder.warehouse_id == warehouse_id,
                WorkOrder.assigned_to.in_(user_ids),
                WorkOrder.status.in_(("ASSIGNED", "IN_PROGRESS")),
                WorkTask.status == "PENDING",
            )
            .group_by(WorkOrder.assigned_to)
        )
    ).all()
    pending_tasks_map = {r[0]: int(r[1]) for r in pending_tasks_rows}

    since = datetime.now(UTC) - timedelta(days=30)
    completed_rows = (
        await db.execute(
            select(WorkTask.executed_by, func.count(WorkTask.id))
            .where(
                WorkTask.warehouse_id == warehouse_id,
                WorkTask.executed_by.in_(user_ids),
                WorkTask.status == "COMPLETED",
                WorkTask.executed_at >= since,
            )
            .group_by(WorkTask.executed_by)
        )
    ).all()
    completed_map = {r[0]: int(r[1]) for r in completed_rows}

    recs: list[AssigneeRecommendation] = []
    for uid, full_name in candidates:
        ao = active_orders_map.get(uid, 0)
        pt = pending_tasks_map.get(uid, 0)
        comp = completed_map.get(uid, 0)
        score = max(0.05, min(0.99, 0.85 - ao * 0.15 - pt * 0.02 + min(0.14, comp * 0.005)))
        reasons = [f"Holds required role for {wo.work_type}"]
        if ao == 0:
            reasons.append("Currently idle (0 active orders)")
        else:
            reasons.append(f"{ao} active orders, {pt} pending tasks")
        if comp > 0:
            reasons.append(f"{comp} tasks completed in last 30d")

        recs.append(
            AssigneeRecommendation(
                user_id=uid,
                full_name=full_name,
                score=round(score, 4),
                active_orders=ao,
                pending_tasks=pt,
                completed_tasks_30d=comp,
                reasons=reasons,
            )
        )

    recs.sort(key=lambda r: (-r.score, r.active_orders, r.user_id))
    return recs
