from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    require_system_admin_or_warehouse_permission,
    require_warehouse_access,
    require_warehouse_permission,
)
from app.core.database import get_db, run_with_retry
from app.core.pagination import Page, PageParams
from app.modules.inventory.schemas import (
    AdjustmentCreate,
    AdjustmentDetailRead,
    AdjustmentRead,
    AdjustmentUpdate,
    CycleCountCancelRequest,
    CycleCountCreate,
    CycleCountDetailRead,
    CycleCountLineRead,
    CycleCountRead,
    CycleCountRecordLineRequest,
    CycleCountRecountRequest,
    CycleCountStartRequest,
    IntegrityCheckResult,
    RejectAdjustmentRequest,
    ReplenishmentEvaluationItem,
    ReplenishmentRuleCreate,
    ReplenishmentRuleDetailRead,
    ReplenishmentRuleRead,
    ReplenishmentRuleUpdate,
    ReplenishmentRunResult,
    StatusChangeRequest,
    StockBalanceRead,
    StockBalanceSummaryRead,
    StockLedgerRead,
)
from app.modules.inventory.services import (
    accept_cycle_count_line,
    approve_adjustment,
    cancel_adjustment,
    cancel_cycle_count,
    change_stock_status,
    complete_cycle_count,
    create_adjustment,
    create_cycle_count,
    create_replenishment_rule,
    delete_adjustment,
    evaluate_replenishment,
    get_adjustment_detail,
    get_balance_summary,
    get_cycle_count_detail,
    get_replenishment_rule_detail,
    list_adjustments,
    list_balances,
    list_cycle_counts,
    list_ledger,
    list_replenishment_rules,
    record_cycle_count_line,
    recount_cycle_count_line,
    reject_adjustment,
    run_integrity_checks,
    run_replenishment,
    start_cycle_count,
    submit_adjustment,
    submit_cycle_count,
    update_adjustment,
    update_replenishment_rule,
)
from app.security.rbac import Permission, Principal

router = APIRouter(prefix="/warehouses/{warehouse_id}", tags=["inventory"])


@router.get("/inventory/balances", response_model=Page[StockBalanceRead])
async def list_balances_endpoint(
    warehouse_id: int,
    product_id: int | None = Query(None),
    location_id: int | None = Query(None),
    lot_id: int | None = Query(None),
    stock_status: str | None = Query(None, alias="status"),
    only_available: bool = Query(False),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.INVENTORY_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[StockBalanceRead]:
    return await list_balances(
        db,
        warehouse_id,
        params,
        product_id=product_id,
        location_id=location_id,
        lot_id=lot_id,
        status=stock_status,
        only_available=only_available,
    )


@router.get("/inventory/balances/summary", response_model=Page[StockBalanceSummaryRead])
async def get_balance_summary_endpoint(
    warehouse_id: int,
    product_id: int | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.INVENTORY_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[StockBalanceSummaryRead]:
    return await get_balance_summary(db, warehouse_id, params, product_id=product_id)


@router.get("/inventory/ledger", response_model=Page[StockLedgerRead])
async def list_ledger_endpoint(
    warehouse_id: int,
    product_id: int | None = Query(None),
    location_id: int | None = Query(None),
    lot_id: int | None = Query(None),
    movement_type: str | None = Query(None),
    source_type: str | None = Query(None),
    source_id: int | None = Query(None),
    txn_id: UUID | None = Query(None),
    from_date: datetime | None = Query(None),
    to_date: datetime | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.INVENTORY_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[StockLedgerRead]:
    return await list_ledger(
        db,
        warehouse_id,
        params,
        product_id=product_id,
        location_id=location_id,
        lot_id=lot_id,
        movement_type=movement_type,
        source_type=source_type,
        source_id=source_id,
        txn_id=txn_id,
        from_date=from_date,
        to_date=to_date,
    )


@router.post("/inventory/status-change", response_model=list[StockLedgerRead])
async def change_stock_status_endpoint(
    warehouse_id: int,
    body: StatusChangeRequest,
    principal: Principal = require_warehouse_permission(Permission.INVENTORY_ADJUST),
    db: AsyncSession = Depends(get_db),
) -> list[StockLedgerRead]:
    return await change_stock_status(db, warehouse_id, body, principal.id)


@router.get("/inventory/integrity-check", response_model=IntegrityCheckResult)
async def integrity_check_endpoint(
    warehouse_id: int,
    _principal: Principal = require_system_admin_or_warehouse_permission(
        Permission.WAREHOUSE_WRITE
    ),
    db: AsyncSession = Depends(get_db),
) -> IntegrityCheckResult:
    return await run_integrity_checks(db, warehouse_id)


@router.get("/adjustments", response_model=Page[AdjustmentRead])
async def list_adjustments_endpoint(
    warehouse_id: int,
    adj_status: str | None = Query(None, alias="status"),
    reason_code: str | None = Query(None),
    created_by: int | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.INVENTORY_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[AdjustmentRead]:
    return await list_adjustments(
        db,
        warehouse_id,
        params,
        status=adj_status,
        reason_code=reason_code,
        created_by=created_by,
    )


@router.post(
    "/adjustments",
    response_model=AdjustmentDetailRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_adjustment_endpoint(
    warehouse_id: int,
    body: AdjustmentCreate,
    principal: Principal = require_warehouse_access(),
    db: AsyncSession = Depends(get_db),
) -> AdjustmentDetailRead:
    return await create_adjustment(db, warehouse_id, body, principal.id)


@router.get("/adjustments/{adjustment_id}", response_model=AdjustmentDetailRead)
async def get_adjustment_endpoint(
    warehouse_id: int,
    adjustment_id: int,
    _principal: Principal = require_warehouse_permission(Permission.INVENTORY_READ),
    db: AsyncSession = Depends(get_db),
) -> AdjustmentDetailRead:
    return await get_adjustment_detail(db, warehouse_id, adjustment_id)


@router.patch("/adjustments/{adjustment_id}", response_model=AdjustmentDetailRead)
async def update_adjustment_endpoint(
    warehouse_id: int,
    adjustment_id: int,
    body: AdjustmentUpdate,
    principal: Principal = require_warehouse_access(),
    db: AsyncSession = Depends(get_db),
) -> AdjustmentDetailRead:
    return await update_adjustment(db, warehouse_id, adjustment_id, body, principal)


@router.delete("/adjustments/{adjustment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_adjustment_endpoint(
    warehouse_id: int,
    adjustment_id: int,
    principal: Principal = require_warehouse_access(),
    db: AsyncSession = Depends(get_db),
) -> None:
    await delete_adjustment(db, warehouse_id, adjustment_id, principal)


@router.post("/adjustments/{adjustment_id}/submit", response_model=AdjustmentDetailRead)
async def submit_adjustment_endpoint(
    warehouse_id: int,
    adjustment_id: int,
    principal: Principal = require_warehouse_access(),
    db: AsyncSession = Depends(get_db),
) -> AdjustmentDetailRead:
    return await submit_adjustment(db, warehouse_id, adjustment_id, principal)


@router.post("/adjustments/{adjustment_id}/approve", response_model=AdjustmentDetailRead)
async def approve_adjustment_endpoint(
    warehouse_id: int,
    adjustment_id: int,
    principal: Principal = require_warehouse_permission(Permission.INVENTORY_ADJUST_APPROVE),
    db: AsyncSession = Depends(get_db),
) -> AdjustmentDetailRead:
    return await approve_adjustment(db, warehouse_id, adjustment_id, principal.id)


@router.post("/adjustments/{adjustment_id}/reject", response_model=AdjustmentDetailRead)
async def reject_adjustment_endpoint(
    warehouse_id: int,
    adjustment_id: int,
    body: RejectAdjustmentRequest,
    principal: Principal = require_warehouse_permission(Permission.INVENTORY_ADJUST_APPROVE),
    db: AsyncSession = Depends(get_db),
) -> AdjustmentDetailRead:
    return await reject_adjustment(
        db, warehouse_id, adjustment_id, body.rejection_reason, principal.id
    )


@router.post("/adjustments/{adjustment_id}/cancel", response_model=AdjustmentDetailRead)
async def cancel_adjustment_endpoint(
    warehouse_id: int,
    adjustment_id: int,
    principal: Principal = require_warehouse_access(),
    db: AsyncSession = Depends(get_db),
) -> AdjustmentDetailRead:
    return await cancel_adjustment(db, warehouse_id, adjustment_id, principal)


# --- Replenishment (Phase 2) ---


@router.get("/replenishment-rules", response_model=Page[ReplenishmentRuleRead])
async def list_replenishment_rules_endpoint(
    warehouse_id: int,
    location_id: int | None = Query(None),
    product_id: int | None = Query(None),
    is_active: bool | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.INVENTORY_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[ReplenishmentRuleRead]:
    return await list_replenishment_rules(
        db,
        warehouse_id,
        params,
        location_id=location_id,
        product_id=product_id,
        is_active=is_active,
    )


@router.post(
    "/replenishment-rules",
    response_model=ReplenishmentRuleRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_replenishment_rule_endpoint(
    warehouse_id: int,
    body: ReplenishmentRuleCreate,
    principal: Principal = require_warehouse_permission(Permission.INVENTORY_MOVE),
    db: AsyncSession = Depends(get_db),
) -> ReplenishmentRuleRead:
    return await create_replenishment_rule(db, warehouse_id, body, principal.id)


@router.get("/replenishment-rules/{rule_id}", response_model=ReplenishmentRuleDetailRead)
async def get_replenishment_rule_endpoint(
    warehouse_id: int,
    rule_id: int,
    _principal: Principal = require_warehouse_permission(Permission.INVENTORY_READ),
    db: AsyncSession = Depends(get_db),
) -> ReplenishmentRuleDetailRead:
    return await get_replenishment_rule_detail(db, warehouse_id, rule_id)


@router.patch("/replenishment-rules/{rule_id}", response_model=ReplenishmentRuleRead)
async def update_replenishment_rule_endpoint(
    warehouse_id: int,
    rule_id: int,
    body: ReplenishmentRuleUpdate,
    principal: Principal = require_warehouse_permission(Permission.INVENTORY_MOVE),
    db: AsyncSession = Depends(get_db),
) -> ReplenishmentRuleRead:
    return await update_replenishment_rule(db, warehouse_id, rule_id, body, principal.id)


@router.post("/replenishment/evaluate", response_model=list[ReplenishmentEvaluationItem])
async def evaluate_replenishment_endpoint(
    warehouse_id: int,
    _principal: Principal = require_warehouse_permission(Permission.INVENTORY_READ),
    db: AsyncSession = Depends(get_db),
) -> list[ReplenishmentEvaluationItem]:
    return await evaluate_replenishment(db, warehouse_id)


@router.post("/replenishment/run", response_model=ReplenishmentRunResult)
async def run_replenishment_endpoint(
    warehouse_id: int,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> ReplenishmentRunResult:
    return await run_with_retry(db, lambda: run_replenishment(db, warehouse_id, principal.id))


# --- Cycle Counts (Phase 2) ---


@router.get("/cycle-counts", response_model=Page[CycleCountRead])
async def list_cycle_counts_endpoint(
    warehouse_id: int,
    cc_status: str | None = Query(None, alias="status"),
    count_type: str | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.INVENTORY_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[CycleCountRead]:
    return await list_cycle_counts(
        db, warehouse_id, params, status=cc_status, count_type=count_type
    )


@router.post(
    "/cycle-counts",
    response_model=CycleCountDetailRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_cycle_count_endpoint(
    warehouse_id: int,
    body: CycleCountCreate,
    principal: Principal = require_warehouse_permission(Permission.INVENTORY_COUNT),
    db: AsyncSession = Depends(get_db),
) -> CycleCountDetailRead:
    return await create_cycle_count(db, warehouse_id, body, principal.id)


@router.get("/cycle-counts/{count_id}", response_model=CycleCountDetailRead)
async def get_cycle_count_endpoint(
    warehouse_id: int,
    count_id: int,
    principal: Principal = require_warehouse_permission(Permission.INVENTORY_READ),
    db: AsyncSession = Depends(get_db),
) -> CycleCountDetailRead:
    return await get_cycle_count_detail(db, warehouse_id, count_id, principal)


@router.post("/cycle-counts/{count_id}/start", response_model=CycleCountDetailRead)
async def start_cycle_count_endpoint(
    warehouse_id: int,
    count_id: int,
    body: CycleCountStartRequest | None = None,
    principal: Principal = require_warehouse_permission(Permission.INVENTORY_COUNT),
    db: AsyncSession = Depends(get_db),
) -> CycleCountDetailRead:
    loc_ids = body.location_ids if body else None
    prod_ids = body.product_ids if body else None
    return await run_with_retry(
        db,
        lambda: start_cycle_count(
            db,
            warehouse_id,
            count_id,
            principal.id,
            location_ids=loc_ids,
            product_ids=prod_ids,
        ),
    )


@router.post(
    "/cycle-counts/{count_id}/lines/{line_id}/record",
    response_model=CycleCountLineRead,
)
async def record_cycle_count_line_endpoint(
    warehouse_id: int,
    count_id: int,
    line_id: int,
    body: CycleCountRecordLineRequest,
    principal: Principal = require_warehouse_permission(Permission.INVENTORY_COUNT),
    db: AsyncSession = Depends(get_db),
) -> CycleCountLineRead:
    return await record_cycle_count_line(
        db, warehouse_id, count_id, line_id, body.counted_qty, body.note, principal.id
    )


@router.post("/cycle-counts/{count_id}/submit", response_model=CycleCountDetailRead)
async def submit_cycle_count_endpoint(
    warehouse_id: int,
    count_id: int,
    principal: Principal = require_warehouse_permission(Permission.INVENTORY_COUNT),
    db: AsyncSession = Depends(get_db),
) -> CycleCountDetailRead:
    return await submit_cycle_count(db, warehouse_id, count_id, principal.id)


@router.post(
    "/cycle-counts/{count_id}/lines/{line_id}/recount",
    response_model=CycleCountLineRead,
)
async def recount_cycle_count_line_endpoint(
    warehouse_id: int,
    count_id: int,
    line_id: int,
    body: CycleCountRecountRequest,
    principal: Principal = require_warehouse_permission(Permission.WORK_REVIEW),
    db: AsyncSession = Depends(get_db),
) -> CycleCountLineRead:
    return await recount_cycle_count_line(
        db, warehouse_id, count_id, line_id, body.note, principal.id
    )


@router.post(
    "/cycle-counts/{count_id}/lines/{line_id}/accept",
    response_model=CycleCountLineRead,
)
async def accept_cycle_count_line_endpoint(
    warehouse_id: int,
    count_id: int,
    line_id: int,
    principal: Principal = require_warehouse_permission(Permission.WORK_REVIEW),
    db: AsyncSession = Depends(get_db),
) -> CycleCountLineRead:
    return await accept_cycle_count_line(db, warehouse_id, count_id, line_id, principal.id)


@router.post("/cycle-counts/{count_id}/complete", response_model=CycleCountDetailRead)
async def complete_cycle_count_endpoint(
    warehouse_id: int,
    count_id: int,
    principal: Principal = require_warehouse_permission(Permission.WORK_REVIEW),
    db: AsyncSession = Depends(get_db),
) -> CycleCountDetailRead:
    return await run_with_retry(
        db, lambda: complete_cycle_count(db, warehouse_id, count_id, principal.id)
    )


@router.post("/cycle-counts/{count_id}/cancel", response_model=CycleCountDetailRead)
async def cancel_cycle_count_endpoint(
    warehouse_id: int,
    count_id: int,
    body: CycleCountCancelRequest,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> CycleCountDetailRead:
    return await cancel_cycle_count(db, warehouse_id, count_id, body.reason, principal.id)
