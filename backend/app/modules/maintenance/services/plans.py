from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.auth.service import get_service_account_id
from app.modules.maintenance.models import MaintenanceOrder, MaintenancePlan
from app.modules.maintenance.schemas import (
    GenerateDuePlansResult,
    MaintenancePlanCreate,
    MaintenancePlanRead,
    MaintenancePlanUpdate,
)
from app.modules.maintenance.services.assets import get_asset
from app.modules.warehouses.service import next_doc_code


async def get_plan(
    db: AsyncSession, warehouse_id: int, plan_id: int, *, lock: bool = False
) -> MaintenancePlan:
    stmt = select(MaintenancePlan).where(
        MaintenancePlan.warehouse_id == warehouse_id,
        MaintenancePlan.id == plan_id,
    )
    if lock:
        stmt = stmt.with_for_update()
    plan = (await db.execute(stmt)).scalar_one_or_none()
    if plan is None:
        raise NotFoundError(f"Maintenance plan {plan_id} not found")
    return plan


async def list_maintenance_plans(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    asset_id: int | None = None,
    is_active: bool | None = None,
    due_before: date | None = None,
) -> Page[MaintenancePlanRead]:
    stmt = select(MaintenancePlan).where(MaintenancePlan.warehouse_id == warehouse_id)
    if asset_id is not None:
        stmt = stmt.where(MaintenancePlan.asset_id == asset_id)
    if is_active is not None:
        stmt = stmt.where(MaintenancePlan.is_active.is_(is_active))
    if due_before is not None:
        stmt = stmt.where(MaintenancePlan.next_due_date <= due_before)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(MaintenancePlan.next_due_date.asc(), MaintenancePlan.id.asc())
                .offset(params.offset)
                .limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([MaintenancePlanRead.model_validate(r) for r in rows], total, params)


async def create_maintenance_plan(
    db: AsyncSession, warehouse_id: int, data: MaintenancePlanCreate, actor_id: int
) -> MaintenancePlanRead:
    asset = await get_asset(db, warehouse_id, data.asset_id)
    if asset.status == "RETIRED":
        raise ConflictError("Cannot create maintenance plan for RETIRED asset")

    plan = MaintenancePlan(
        warehouse_id=warehouse_id,
        asset_id=asset.id,
        title=data.title.strip(),
        description=data.description,
        interval_days=data.interval_days,
        lead_days=data.lead_days,
        next_due_date=data.next_due_date,
        is_active=data.is_active,
        created_by=actor_id,
    )
    db.add(plan)
    await db.flush()
    await db.refresh(plan)
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="maintenance_plan",
        entity_id=plan.id,
        action="CREATE",
        warehouse_id=warehouse_id,
    )
    return MaintenancePlanRead.model_validate(plan)


async def update_maintenance_plan(
    db: AsyncSession,
    warehouse_id: int,
    plan_id: int,
    data: MaintenancePlanUpdate,
    actor_id: int,
) -> MaintenancePlanRead:
    plan = await get_plan(db, warehouse_id, plan_id, lock=True)
    if data.title is not None:
        plan.title = data.title.strip()
    if data.description is not None:
        plan.description = data.description
    if data.interval_days is not None:
        plan.interval_days = data.interval_days
    if data.lead_days is not None:
        plan.lead_days = data.lead_days
    if data.next_due_date is not None:
        plan.next_due_date = data.next_due_date
    if data.is_active is not None:
        plan.is_active = data.is_active

    await db.flush()
    await db.refresh(plan)
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="maintenance_plan",
        entity_id=plan.id,
        action="UPDATE",
        warehouse_id=warehouse_id,
    )
    return MaintenancePlanRead.model_validate(plan)


async def generate_due_maintenance_orders(
    db: AsyncSession, warehouse_id: int, actor_id: int
) -> GenerateDuePlansResult:
    today = datetime.now(UTC).date()
    plans = (
        (
            await db.execute(
                select(MaintenancePlan)
                .where(
                    MaintenancePlan.warehouse_id == warehouse_id,
                    MaintenancePlan.is_active.is_(True),
                )
                .order_by(MaintenancePlan.id.asc())
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )

    svc_actor = await get_service_account_id(db)
    now = datetime.now(UTC)
    created_ids: list[int] = []

    for plan in plans:
        trigger_date = plan.next_due_date - timedelta(days=plan.lead_days)
        if today < trigger_date:
            continue

        asset = await get_asset(db, warehouse_id, plan.asset_id)
        if asset.status == "RETIRED":
            continue

        open_existing = (
            await db.execute(
                select(MaintenanceOrder.id).where(
                    MaintenanceOrder.warehouse_id == warehouse_id,
                    MaintenanceOrder.plan_id == plan.id,
                    MaintenanceOrder.status.notin_(("CLOSED", "REJECTED", "CANCELLED")),
                )
            )
        ).scalar_one_or_none()
        if open_existing is not None:
            continue

        code = await next_doc_code(db, warehouse_id, "MNT")
        mo = MaintenanceOrder(
            warehouse_id=warehouse_id,
            code=code,
            asset_id=plan.asset_id,
            plan_id=plan.id,
            order_type="PREVENTIVE",
            status="APPROVED",
            priority=5,
            title=plan.title,
            description=plan.description,
            requested_by=svc_actor,
            requested_at=now,
            approved_by=svc_actor,
            approved_at=now,
            scheduled_date=plan.next_due_date,
        )
        db.add(mo)
        await db.flush()
        created_ids.append(mo.id)
        await record_audit(
            db,
            actor_id=actor_id,
            entity_type="maintenance_order",
            entity_id=mo.id,
            action="GENERATE_PREVENTIVE",
            warehouse_id=warehouse_id,
            to_status="APPROVED",
            details={"plan_id": plan.id},
        )

    return GenerateDuePlansResult(created_order_ids=created_ids, created_count=len(created_ids))
