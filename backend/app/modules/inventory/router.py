from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    Page,
    PageParams,
    require_system_admin_or_warehouse_permission,
    require_warehouse_access,
    require_warehouse_permission,
)
from app.core.database import get_db
from app.modules.inventory.schemas import (
    AdjustmentCreate,
    AdjustmentDetailRead,
    AdjustmentRead,
    AdjustmentUpdate,
    IntegrityCheckResult,
    RejectAdjustmentRequest,
    StatusChangeRequest,
    StockBalanceRead,
    StockBalanceSummaryRead,
    StockLedgerRead,
)
from app.modules.inventory.services import (
    approve_adjustment,
    cancel_adjustment,
    change_stock_status,
    create_adjustment,
    delete_adjustment,
    get_adjustment_detail,
    get_balance_summary,
    list_adjustments,
    list_balances,
    list_ledger,
    reject_adjustment,
    run_integrity_checks,
    submit_adjustment,
    update_adjustment,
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
