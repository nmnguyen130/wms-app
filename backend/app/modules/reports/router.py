from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_warehouse_permission
from app.core.database import get_db
from app.core.pagination import Page, PageParams
from app.modules.reports.schemas import (
    InventoryAgingItem,
    LotTraceItem,
    MaintenanceDowntimeItem,
    WorkOverdueItem,
)
from app.modules.reports.service import (
    get_inventory_aging_report,
    get_lot_trace_report,
    get_maintenance_downtime_report,
    get_work_overdue_report,
)
from app.security.rbac import Permission, Principal

router = APIRouter(prefix="/warehouses/{warehouse_id}/reports", tags=["reports"])


@router.get("/work-overdue", response_model=Page[WorkOverdueItem])
async def work_overdue_report_endpoint(
    warehouse_id: int,
    work_type: str | None = Query(None),
    assigned_to: int | None = Query(None),
    priority: int | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.WORK_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[WorkOverdueItem]:
    return await get_work_overdue_report(
        db,
        warehouse_id,
        params,
        work_type=work_type,
        assigned_to=assigned_to,
        priority=priority,
    )


@router.get("/lot-trace", response_model=Page[LotTraceItem])
async def lot_trace_report_endpoint(
    warehouse_id: int,
    lot_id: int | None = Query(None),
    lot_number: str | None = Query(None),
    product_id: int | None = Query(None),
    from_date: datetime | None = Query(None),
    to_date: datetime | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.INVENTORY_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[LotTraceItem]:
    return await get_lot_trace_report(
        db,
        warehouse_id,
        params,
        lot_id=lot_id,
        lot_number=lot_number,
        product_id=product_id,
        from_date=from_date,
        to_date=to_date,
    )


@router.get("/inventory-aging", response_model=Page[InventoryAgingItem])
async def inventory_aging_report_endpoint(
    warehouse_id: int,
    expiring_within_days: int | None = Query(None, ge=0),
    include_expired: bool = Query(True),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.INVENTORY_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[InventoryAgingItem]:
    return await get_inventory_aging_report(
        db,
        warehouse_id,
        params,
        expiring_within_days=expiring_within_days,
        include_expired=include_expired,
    )


@router.get("/maintenance-downtime", response_model=list[MaintenanceDowntimeItem])
async def maintenance_downtime_report_endpoint(
    warehouse_id: int,
    from_date: datetime | None = Query(None),
    to_date: datetime | None = Query(None),
    _principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_READ),
    db: AsyncSession = Depends(get_db),
) -> list[MaintenanceDowntimeItem]:
    return await get_maintenance_downtime_report(
        db,
        warehouse_id,
        from_date=from_date,
        to_date=to_date,
    )
