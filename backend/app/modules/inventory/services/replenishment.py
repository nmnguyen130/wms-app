from decimal import Decimal

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.auth.service import get_service_account_id
from app.modules.catalog.models import Product
from app.modules.inventory.models import ReplenishmentRule, StockBalance
from app.modules.inventory.schemas import (
    ReplenishmentEvaluationItem,
    ReplenishmentRuleCreate,
    ReplenishmentRuleDetailRead,
    ReplenishmentRuleRead,
    ReplenishmentRuleUpdate,
    ReplenishmentRunResult,
)
from app.modules.locations.service import get_location
from app.modules.work.models import WorkOrder, WorkTask
from app.modules.work.services import add_work_task, create_work_order


async def _pick_face_metrics(
    db: AsyncSession, warehouse_id: int, location_id: int, product_id: int
) -> tuple[Decimal, Decimal, Decimal]:
    bal_row = (
        await db.execute(
            select(
                func.coalesce(func.sum(StockBalance.on_hand_qty), 0),
                func.coalesce(func.sum(StockBalance.reserved_qty), 0),
            ).where(
                StockBalance.warehouse_id == warehouse_id,
                StockBalance.location_id == location_id,
                StockBalance.product_id == product_id,
                StockBalance.status == "AVAILABLE",
            )
        )
    ).one()
    on_hand = Decimal(bal_row[0])
    reserved = Decimal(bal_row[1])

    open_rep = (
        await db.execute(
            select(func.coalesce(func.sum(WorkTask.expected_qty), 0))
            .join(WorkOrder, WorkOrder.id == WorkTask.work_order_id)
            .where(
                WorkTask.warehouse_id == warehouse_id,
                WorkTask.to_location_id == location_id,
                WorkTask.status.in_(("PENDING", "SKIPPED")),
                WorkOrder.work_type == "REPLENISH",
            )
            .join(StockBalance, StockBalance.id == WorkTask.source_balance_id)
            .where(StockBalance.product_id == product_id)
        )
    ).scalar_one()
    return on_hand, reserved, Decimal(open_rep)


async def list_replenishment_rules(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    location_id: int | None = None,
    product_id: int | None = None,
    is_active: bool | None = None,
) -> Page[ReplenishmentRuleRead]:
    stmt = select(ReplenishmentRule).where(ReplenishmentRule.warehouse_id == warehouse_id)
    if location_id is not None:
        stmt = stmt.where(ReplenishmentRule.location_id == location_id)
    if product_id is not None:
        stmt = stmt.where(ReplenishmentRule.product_id == product_id)
    if is_active is not None:
        stmt = stmt.where(ReplenishmentRule.is_active.is_(is_active))

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(ReplenishmentRule.id.desc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([ReplenishmentRuleRead.model_validate(r) for r in rows], total, params)


async def get_replenishment_rule_detail(
    db: AsyncSession, warehouse_id: int, rule_id: int
) -> ReplenishmentRuleDetailRead:
    rule = (
        await db.execute(
            select(ReplenishmentRule).where(
                ReplenishmentRule.warehouse_id == warehouse_id,
                ReplenishmentRule.id == rule_id,
            )
        )
    ).scalar_one_or_none()
    if rule is None:
        raise NotFoundError(f"Replenishment rule {rule_id} not found")
    on_hand, reserved, open_rep = await _pick_face_metrics(
        db, warehouse_id, rule.location_id, rule.product_id
    )
    base = ReplenishmentRuleRead.model_validate(rule)
    return ReplenishmentRuleDetailRead(
        **base.model_dump(),
        on_hand_qty=on_hand,
        reserved_qty=reserved,
        open_replenish_qty=open_rep,
    )


async def create_replenishment_rule(
    db: AsyncSession, warehouse_id: int, data: ReplenishmentRuleCreate, actor_id: int
) -> ReplenishmentRuleRead:
    loc = await get_location(db, warehouse_id, data.location_id)
    if not loc.is_pickable or not loc.is_active:
        raise BadRequestError("Replenishment rule location must be an active pickable location")
    prod = await db.get(Product, data.product_id)
    if prod is None or not prod.is_active:
        raise NotFoundError(f"Active product {data.product_id} not found")
    if data.target_qty <= data.min_qty:
        raise BadRequestError("target_qty must be greater than min_qty")

    existing = (
        await db.execute(
            select(ReplenishmentRule).where(
                ReplenishmentRule.location_id == data.location_id,
                ReplenishmentRule.product_id == data.product_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("Replenishment rule already exists for this location and product")

    rule = ReplenishmentRule(
        warehouse_id=warehouse_id,
        location_id=data.location_id,
        product_id=data.product_id,
        min_qty=data.min_qty,
        target_qty=data.target_qty,
        is_active=data.is_active,
    )
    db.add(rule)
    await db.flush()
    await db.refresh(rule)
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="replenishment_rule",
        entity_id=rule.id,
        action="CREATE",
        warehouse_id=warehouse_id,
    )
    return ReplenishmentRuleRead.model_validate(rule)


async def update_replenishment_rule(
    db: AsyncSession,
    warehouse_id: int,
    rule_id: int,
    data: ReplenishmentRuleUpdate,
    actor_id: int,
) -> ReplenishmentRuleRead:
    rule = (
        await db.execute(
            select(ReplenishmentRule)
            .where(
                ReplenishmentRule.warehouse_id == warehouse_id,
                ReplenishmentRule.id == rule_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if rule is None:
        raise NotFoundError(f"Replenishment rule {rule_id} not found")

    new_min = data.min_qty if data.min_qty is not None else rule.min_qty
    new_target = data.target_qty if data.target_qty is not None else rule.target_qty
    if new_target <= new_min:
        raise BadRequestError("target_qty must be greater than min_qty")

    rule.min_qty = new_min
    rule.target_qty = new_target
    if data.is_active is not None:
        rule.is_active = data.is_active
    await db.flush()
    await db.refresh(rule)
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="replenishment_rule",
        entity_id=rule.id,
        action="UPDATE",
        warehouse_id=warehouse_id,
    )
    return ReplenishmentRuleRead.model_validate(rule)


async def evaluate_replenishment(
    db: AsyncSession, warehouse_id: int
) -> list[ReplenishmentEvaluationItem]:
    rules = (
        (
            await db.execute(
                select(ReplenishmentRule)
                .where(
                    ReplenishmentRule.warehouse_id == warehouse_id,
                    ReplenishmentRule.is_active.is_(True),
                )
                .order_by(ReplenishmentRule.id.asc())
            )
        )
        .scalars()
        .all()
    )
    items: list[ReplenishmentEvaluationItem] = []
    for rule in rules:
        on_hand, reserved, open_rep = await _pick_face_metrics(
            db, warehouse_id, rule.location_id, rule.product_id
        )
        net_qty = on_hand - reserved + open_rep
        if net_qty < rule.min_qty:
            items.append(
                ReplenishmentEvaluationItem(
                    rule_id=rule.id,
                    location_id=rule.location_id,
                    product_id=rule.product_id,
                    min_qty=rule.min_qty,
                    target_qty=rule.target_qty,
                    on_hand_qty=on_hand,
                    reserved_qty=reserved,
                    open_replenish_qty=open_rep,
                    needed_qty=rule.target_qty - net_qty,
                )
            )
    return items


async def run_replenishment(
    db: AsyncSession, warehouse_id: int, actor_id: int
) -> ReplenishmentRunResult:
    candidates_to_replenish = await evaluate_replenishment(db, warehouse_id)
    if not candidates_to_replenish:
        return ReplenishmentRunResult(work_order_id=None, work_order_code=None, tasks_created=0)

    wo: WorkOrder | None = None
    tasks_created = 0
    for item in candidates_to_replenish:
        needed = item.needed_qty
        sources = (
            await db.execute(
                text(
                    """
                    SELECT b.id, b.on_hand_qty - b.reserved_qty AS available
                    FROM stock_balances b
                    JOIN locations l ON l.id = b.location_id
                      AND l.is_active AND l.can_store_inventory
                      AND l.location_type = 'STORAGE' AND NOT l.is_pickable
                    LEFT JOIN lots lo ON lo.id = b.lot_id
                    WHERE b.warehouse_id = :wh
                      AND b.product_id = :product
                      AND b.location_id <> :dest_loc
                      AND b.status = 'AVAILABLE'
                      AND b.on_hand_qty > b.reserved_qty
                      AND (lo.expiry_date IS NULL OR lo.expiry_date > current_date)
                      AND NOT EXISTS (
                        SELECT 1 FROM cycle_count_lines c
                        WHERE c.location_id = b.location_id AND c.product_id = b.product_id
                          AND c.lot_id IS NOT DISTINCT FROM b.lot_id AND c.status <> 'ACCEPTED'
                      )
                    ORDER BY lo.expiry_date ASC NULLS LAST, b.id ASC
                    FOR UPDATE OF b
                    """
                ),
                {"wh": warehouse_id, "product": item.product_id, "dest_loc": item.location_id},
            )
        ).all()

        for src in sources:
            if needed <= 0:
                break
            take = min(needed, Decimal(src.available))
            if take <= 0:
                continue
            if wo is None:
                svc_actor = await get_service_account_id(db)
                wo = await create_work_order(
                    db,
                    warehouse_id=warehouse_id,
                    work_type="REPLENISH",
                    created_by=svc_actor,
                    priority=4,
                )
            await add_work_task(
                db,
                work_order=wo,
                source_balance_id=int(src.id),
                to_location_id=item.location_id,
                expected_qty=take,
            )
            needed -= take
            tasks_created += 1

    if wo is not None:
        await record_audit(
            db,
            actor_id=actor_id,
            entity_type="work_order",
            entity_id=wo.id,
            action="REPLENISH_RUN",
            warehouse_id=warehouse_id,
            to_status=wo.status,
            details={"tasks_created": tasks_created},
        )
    return ReplenishmentRunResult(
        work_order_id=wo.id if wo else None,
        work_order_code=wo.code if wo else None,
        tasks_created=tasks_created,
    )
