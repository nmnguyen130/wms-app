from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.ai.models import AIInsight
from app.modules.ai.schemas import (
    AIInsightRead,
    InsightApplyRequest,
    InsightApplyResponse,
)
from app.modules.audit.service import record_audit
from app.modules.inbound.schemas import PurchaseOrderCreate, PurchaseOrderLineInput
from app.modules.inbound.services.purchase_orders import create_purchase_order
from app.modules.inventory.schemas import CycleCountCreate
from app.modules.inventory.services.cycle_counts import create_cycle_count
from app.modules.maintenance.schemas import MaintenanceOrderCreate
from app.modules.maintenance.services.orders import create_maintenance_order
from app.modules.work.schemas import MoveTaskInput, MoveWorkOrderCreate
from app.modules.work.services.orders import create_move_work_order
from app.security.rbac import Permission, Principal, enforce_warehouse_permission


async def upsert_insight(
    db: AsyncSession,
    *,
    warehouse_id: int,
    insight_type: str,
    severity: str,
    title: str,
    summary: str,
    confidence_score: Decimal,
    entity_type: str | None,
    entity_id: int | None,
    dedupe_key: str,
    payload: dict[str, Any],
) -> tuple[AIInsight, bool]:
    existing = (
        await db.execute(
            select(AIInsight)
            .where(
                AIInsight.warehouse_id == warehouse_id,
                AIInsight.dedupe_key == dedupe_key,
                AIInsight.status.in_(("OPEN", "ACKNOWLEDGED")),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    if existing is not None:
        existing.severity = severity
        existing.title = title
        existing.summary = summary
        existing.confidence_score = confidence_score
        existing.payload = payload
        await db.flush()
        return existing, False

    row = AIInsight(
        warehouse_id=warehouse_id,
        insight_type=insight_type,
        severity=severity,
        status="OPEN",
        title=title,
        summary=summary,
        confidence_score=confidence_score,
        entity_type=entity_type,
        entity_id=entity_id,
        dedupe_key=dedupe_key,
        payload=payload,
    )
    db.add(row)
    await db.flush()
    return row, True


async def list_insights(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    insight_type: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    entity_type: str | None = None,
) -> Page[AIInsightRead]:
    stmt = select(AIInsight).where(AIInsight.warehouse_id == warehouse_id)
    if insight_type is not None:
        stmt = stmt.where(AIInsight.insight_type == insight_type)
    if severity is not None:
        stmt = stmt.where(AIInsight.severity == severity)
    if status is not None:
        stmt = stmt.where(AIInsight.status == status)
    if entity_type is not None:
        stmt = stmt.where(AIInsight.entity_type == entity_type)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(AIInsight.created_at.desc(), AIInsight.id.desc())
                .offset(params.offset)
                .limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([AIInsightRead.model_validate(r) for r in rows], total, params)


async def get_insight(
    db: AsyncSession, warehouse_id: int, insight_id: int, *, lock: bool = False
) -> AIInsight:
    stmt = select(AIInsight).where(
        AIInsight.warehouse_id == warehouse_id,
        AIInsight.id == insight_id,
    )
    if lock:
        stmt = stmt.with_for_update()
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"AI insight {insight_id} not found")
    return row


async def acknowledge_insight(
    db: AsyncSession, warehouse_id: int, insight_id: int, actor_id: int
) -> AIInsightRead:
    insight = await get_insight(db, warehouse_id, insight_id, lock=True)
    if insight.status != "OPEN":
        raise ConflictError(f"Cannot acknowledge insight in status {insight.status}")
    insight.status = "ACKNOWLEDGED"
    insight.acknowledged_by = actor_id
    insight.acknowledged_at = datetime.now(UTC)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="ai_insight",
        entity_id=insight.id,
        action="ACKNOWLEDGE",
        warehouse_id=warehouse_id,
        from_status="OPEN",
        to_status="ACKNOWLEDGED",
    )
    return AIInsightRead.model_validate(insight)


async def dismiss_insight(
    db: AsyncSession,
    warehouse_id: int,
    insight_id: int,
    actor_id: int,
    resolution_note: str,
) -> AIInsightRead:
    insight = await get_insight(db, warehouse_id, insight_id, lock=True)
    if insight.status not in ("OPEN", "ACKNOWLEDGED"):
        raise ConflictError(f"Cannot dismiss insight in status {insight.status}")
    prev = insight.status
    insight.status = "DISMISSED"
    insight.resolved_by = actor_id
    insight.resolved_at = datetime.now(UTC)
    insight.resolution_note = resolution_note
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="ai_insight",
        entity_id=insight.id,
        action="DISMISS",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="DISMISSED",
        details={"resolution_note": resolution_note},
    )
    return AIInsightRead.model_validate(insight)


async def apply_insight(
    db: AsyncSession,
    warehouse_id: int,
    insight_id: int,
    principal: Principal,
    body: InsightApplyRequest,
) -> InsightApplyResponse:
    insight = await get_insight(db, warehouse_id, insight_id, lock=True)
    if insight.status not in ("OPEN", "ACKNOWLEDGED"):
        raise ConflictError(f"Cannot apply insight in status {insight.status}")

    action = body.action
    if action is None:
        default_map = {
            "PICK_EXCEPTION_HOTSPOT": "CREATE_SPOT_COUNT",
            "SHRINKAGE_ANOMALY": "CREATE_SPOT_COUNT",
            "SLOTTING_OPTIMIZATION": "CREATE_MOVE_WORK_ORDER",
            "STOCKOUT_RISK": "CREATE_DRAFT_PO",
            "REORDER_SUGGESTION": "CREATE_DRAFT_PO",
            "PREDICTIVE_MAINTENANCE": "CREATE_MAINTENANCE_ORDER",
        }
        action = default_map.get(insight.insight_type)  # type: ignore[assignment]
    if action is None:
        raise BadRequestError(
            f"No default action for insight type {insight.insight_type}; specify action"
        )

    payload = insight.payload or {}
    applied_type: str
    applied_id: int

    if action == "CREATE_SPOT_COUNT":
        enforce_warehouse_permission(principal, warehouse_id, Permission.INVENTORY_COUNT)
        loc_ids = [int(payload["location_id"])] if payload.get("location_id") else None
        prod_ids = [int(payload["product_id"])] if payload.get("product_id") else None
        if not loc_ids and not prod_ids and insight.entity_type == "LOCATION" and insight.entity_id:
            loc_ids = [insight.entity_id]
        if not loc_ids and not prod_ids and insight.entity_type == "PRODUCT" and insight.entity_id:
            prod_ids = [insight.entity_id]
        cc = await create_cycle_count(
            db,
            warehouse_id,
            CycleCountCreate(
                count_type="SPOT",
                blind_count=True,
                location_ids=loc_ids,
                product_ids=prod_ids,
                note=body.note or f"From AI insight #{insight.id}: {insight.title}",
            ),
            principal.id,
        )
        applied_type, applied_id = "CYCLE_COUNT", cc.id

    elif action == "CREATE_MOVE_WORK_ORDER":
        enforce_warehouse_permission(principal, warehouse_id, Permission.INVENTORY_MOVE)
        from_loc = payload.get("from_location_id")
        to_loc = payload.get("to_location_id")
        prod_id = payload.get("product_id")
        qty_val = body.qty or (Decimal(str(payload["qty"])) if payload.get("qty") else None)
        if not from_loc or not to_loc or not prod_id or not qty_val:
            raise BadRequestError(
                "Insight payload missing move parameters "
                "(from_location_id, to_location_id, product_id, qty)"
            )
        wo = await create_move_work_order(
            db,
            warehouse_id,
            MoveWorkOrderCreate(
                tasks=[
                    MoveTaskInput(
                        source_location_id=int(from_loc),
                        to_location_id=int(to_loc),
                        product_id=int(prod_id),
                        lot_id=int(payload["lot_id"]) if payload.get("lot_id") else None,
                        qty=qty_val,
                    )
                ],
                note=body.note or f"From AI insight #{insight.id}: {insight.title}",
            ),
            principal.id,
        )
        applied_type, applied_id = "WORK_ORDER", wo.id

    elif action == "CREATE_DRAFT_PO":
        enforce_warehouse_permission(principal, warehouse_id, Permission.INBOUND_WRITE)
        supplier_id = body.supplier_id or payload.get("supplier_id")
        prod_id = payload.get("product_id") or (
            insight.entity_id if insight.entity_type == "PRODUCT" else None
        )
        qty_val = body.qty or (Decimal(str(payload["qty"])) if payload.get("qty") else Decimal("1"))
        if not supplier_id or not prod_id:
            raise BadRequestError("supplier_id and product_id are required to create a draft PO")
        po = await create_purchase_order(
            db,
            warehouse_id,
            PurchaseOrderCreate(
                supplier_id=int(supplier_id),
                note=body.note or f"Draft PO from AI insight #{insight.id}: {insight.title}",
                lines=[PurchaseOrderLineInput(product_id=int(prod_id), ordered_qty=qty_val)],
            ),
            principal.id,
        )
        applied_type, applied_id = "PURCHASE_ORDER", po.id

    elif action == "CREATE_MAINTENANCE_ORDER":
        enforce_warehouse_permission(principal, warehouse_id, Permission.MAINTENANCE_WRITE)
        asset_id = payload.get("asset_id") or (
            insight.entity_id if insight.entity_type == "ASSET" else None
        )
        if not asset_id:
            raise BadRequestError("asset_id is required to create a maintenance order")
        mo = await create_maintenance_order(
            db,
            warehouse_id,
            MaintenanceOrderCreate(
                asset_id=int(asset_id),
                order_type="INSPECTION",
                priority=3,
                title=f"AI Inspection: {insight.title[:80]}",
                description=body.note or insight.summary,
            ),
            principal.id,
        )
        applied_type, applied_id = "MAINTENANCE_ORDER", mo.id
    else:
        raise BadRequestError(f"Unsupported action: {action}")

    prev = insight.status
    insight.status = "APPLIED"
    insight.resolved_by = principal.id
    insight.resolved_at = datetime.now(UTC)
    insight.resolution_note = body.note or f"Applied via {action}"
    insight.applied_entity_type = applied_type
    insight.applied_entity_id = applied_id
    await db.flush()

    await record_audit(
        db,
        actor_id=principal.id,
        entity_type="ai_insight",
        entity_id=insight.id,
        action="APPLY",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="APPLIED",
        details={
            "action": action,
            "applied_entity_type": applied_type,
            "applied_entity_id": applied_id,
        },
    )
    return InsightApplyResponse(
        insight=AIInsightRead.model_validate(insight),
        applied_entity_type=applied_type,
        applied_entity_id=applied_id,
    )
