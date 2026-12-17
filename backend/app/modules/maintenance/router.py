from datetime import date

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_warehouse_permission
from app.core.database import get_db, run_with_retry
from app.core.pagination import Page, PageParams
from app.modules.maintenance.schemas import (
    AssetAssignmentCreate,
    AssetAssignmentRead,
    AssetCreate,
    AssetDetailRead,
    AssetRead,
    AssetStatusChangeRequest,
    AssetUpdate,
    GenerateDuePlansResult,
    MaintenanceOrderAssignRequest,
    MaintenanceOrderCompleteRequest,
    MaintenanceOrderCreate,
    MaintenanceOrderDetailRead,
    MaintenanceOrderPartCreate,
    MaintenanceOrderPartRead,
    MaintenanceOrderRead,
    MaintenanceOrderRejectCancelRequest,
    MaintenanceOrderVerifyRequest,
    MaintenancePlanCreate,
    MaintenancePlanRead,
    MaintenancePlanUpdate,
)
from app.modules.maintenance.services import (
    add_maintenance_order_part,
    approve_maintenance_order,
    assign_asset,
    assign_maintenance_order,
    cancel_maintenance_order,
    change_asset_status,
    complete_maintenance_order,
    create_asset,
    create_maintenance_order,
    create_maintenance_plan,
    generate_due_maintenance_orders,
    get_asset_detail,
    get_maintenance_order_detail,
    list_asset_assignments,
    list_assets,
    list_maintenance_orders,
    list_maintenance_plans,
    reject_maintenance_order,
    release_asset,
    start_maintenance_order,
    update_asset,
    update_maintenance_plan,
    verify_maintenance_order,
    wait_parts_maintenance_order,
)
from app.security.rbac import Permission, Principal

router = APIRouter(prefix="/warehouses/{warehouse_id}", tags=["maintenance"])


# --- Assets ---


@router.get("/assets", response_model=Page[AssetRead])
async def list_assets_endpoint(
    warehouse_id: int,
    asset_type: str | None = Query(None),
    asset_status: str | None = Query(None, alias="status"),
    search: str | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[AssetRead]:
    return await list_assets(
        db,
        warehouse_id,
        params,
        asset_type=asset_type,
        status=asset_status,
        search=search,
    )


@router.post("/assets", response_model=AssetDetailRead, status_code=status.HTTP_201_CREATED)
async def create_asset_endpoint(
    warehouse_id: int,
    body: AssetCreate,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_VERIFY),
    db: AsyncSession = Depends(get_db),
) -> AssetDetailRead:
    return await create_asset(db, warehouse_id, body, principal.id)


@router.get("/assets/{asset_id}", response_model=AssetDetailRead)
async def get_asset_endpoint(
    warehouse_id: int,
    asset_id: int,
    _principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_READ),
    db: AsyncSession = Depends(get_db),
) -> AssetDetailRead:
    return await get_asset_detail(db, warehouse_id, asset_id)


@router.patch("/assets/{asset_id}", response_model=AssetDetailRead)
async def update_asset_endpoint(
    warehouse_id: int,
    asset_id: int,
    body: AssetUpdate,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_VERIFY),
    db: AsyncSession = Depends(get_db),
) -> AssetDetailRead:
    return await update_asset(db, warehouse_id, asset_id, body, principal.id)


@router.post("/assets/{asset_id}/status", response_model=AssetDetailRead)
async def change_asset_status_endpoint(
    warehouse_id: int,
    asset_id: int,
    body: AssetStatusChangeRequest,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_APPROVE),
    db: AsyncSession = Depends(get_db),
) -> AssetDetailRead:
    return await change_asset_status(db, warehouse_id, asset_id, body, principal.id)


@router.get("/assets/{asset_id}/assignments", response_model=list[AssetAssignmentRead])
async def list_asset_assignments_endpoint(
    warehouse_id: int,
    asset_id: int,
    _principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_READ),
    db: AsyncSession = Depends(get_db),
) -> list[AssetAssignmentRead]:
    return await list_asset_assignments(db, warehouse_id, asset_id)


@router.post(
    "/assets/{asset_id}/assign",
    response_model=AssetAssignmentRead,
    status_code=status.HTTP_201_CREATED,
)
async def assign_asset_endpoint(
    warehouse_id: int,
    asset_id: int,
    body: AssetAssignmentCreate,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_VERIFY),
    db: AsyncSession = Depends(get_db),
) -> AssetAssignmentRead:
    return await assign_asset(db, warehouse_id, asset_id, body.user_id, principal.id)


@router.post("/assets/{asset_id}/release", response_model=AssetAssignmentRead)
async def release_asset_endpoint(
    warehouse_id: int,
    asset_id: int,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_READ),
    db: AsyncSession = Depends(get_db),
) -> AssetAssignmentRead:
    return await release_asset(db, warehouse_id, asset_id, principal)


# --- Maintenance Plans ---


@router.get("/maintenance-plans", response_model=Page[MaintenancePlanRead])
async def list_maintenance_plans_endpoint(
    warehouse_id: int,
    asset_id: int | None = Query(None),
    is_active: bool | None = Query(None),
    due_before: date | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[MaintenancePlanRead]:
    return await list_maintenance_plans(
        db,
        warehouse_id,
        params,
        asset_id=asset_id,
        is_active=is_active,
        due_before=due_before,
    )


@router.post(
    "/maintenance-plans",
    response_model=MaintenancePlanRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_maintenance_plan_endpoint(
    warehouse_id: int,
    body: MaintenancePlanCreate,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_VERIFY),
    db: AsyncSession = Depends(get_db),
) -> MaintenancePlanRead:
    return await create_maintenance_plan(db, warehouse_id, body, principal.id)


@router.patch("/maintenance-plans/{plan_id}", response_model=MaintenancePlanRead)
async def update_maintenance_plan_endpoint(
    warehouse_id: int,
    plan_id: int,
    body: MaintenancePlanUpdate,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_VERIFY),
    db: AsyncSession = Depends(get_db),
) -> MaintenancePlanRead:
    return await update_maintenance_plan(db, warehouse_id, plan_id, body, principal.id)


@router.post("/maintenance-plans/generate-due", response_model=GenerateDuePlansResult)
async def generate_due_plans_endpoint(
    warehouse_id: int,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_VERIFY),
    db: AsyncSession = Depends(get_db),
) -> GenerateDuePlansResult:
    return await generate_due_maintenance_orders(db, warehouse_id, principal.id)


# --- Maintenance Orders ---


@router.get("/maintenance-orders", response_model=Page[MaintenanceOrderRead])
async def list_maintenance_orders_endpoint(
    warehouse_id: int,
    mo_status: str | None = Query(None, alias="status"),
    order_type: str | None = Query(None),
    asset_id: int | None = Query(None),
    assigned_to: int | None = Query(None),
    priority: int | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[MaintenanceOrderRead]:
    return await list_maintenance_orders(
        db,
        warehouse_id,
        params,
        status=mo_status,
        order_type=order_type,
        asset_id=asset_id,
        assigned_to=assigned_to,
        priority=priority,
    )


@router.post(
    "/maintenance-orders",
    response_model=MaintenanceOrderDetailRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_maintenance_order_endpoint(
    warehouse_id: int,
    body: MaintenanceOrderCreate,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_WRITE),
    db: AsyncSession = Depends(get_db),
) -> MaintenanceOrderDetailRead:
    return await create_maintenance_order(db, warehouse_id, body, principal.id)


@router.get("/maintenance-orders/{order_id}", response_model=MaintenanceOrderDetailRead)
async def get_maintenance_order_endpoint(
    warehouse_id: int,
    order_id: int,
    _principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_READ),
    db: AsyncSession = Depends(get_db),
) -> MaintenanceOrderDetailRead:
    return await get_maintenance_order_detail(db, warehouse_id, order_id)


@router.post("/maintenance-orders/{order_id}/approve", response_model=MaintenanceOrderDetailRead)
async def approve_maintenance_order_endpoint(
    warehouse_id: int,
    order_id: int,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_APPROVE),
    db: AsyncSession = Depends(get_db),
) -> MaintenanceOrderDetailRead:
    return await approve_maintenance_order(db, warehouse_id, order_id, principal.id)


@router.post("/maintenance-orders/{order_id}/reject", response_model=MaintenanceOrderDetailRead)
async def reject_maintenance_order_endpoint(
    warehouse_id: int,
    order_id: int,
    body: MaintenanceOrderRejectCancelRequest,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_APPROVE),
    db: AsyncSession = Depends(get_db),
) -> MaintenanceOrderDetailRead:
    return await reject_maintenance_order(
        db, warehouse_id, order_id, body.cancel_reason, principal.id
    )


@router.post("/maintenance-orders/{order_id}/assign", response_model=MaintenanceOrderDetailRead)
async def assign_maintenance_order_endpoint(
    warehouse_id: int,
    order_id: int,
    body: MaintenanceOrderAssignRequest,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_VERIFY),
    db: AsyncSession = Depends(get_db),
) -> MaintenanceOrderDetailRead:
    return await assign_maintenance_order(db, warehouse_id, order_id, body, principal.id)


@router.post("/maintenance-orders/{order_id}/start", response_model=MaintenanceOrderDetailRead)
async def start_maintenance_order_endpoint(
    warehouse_id: int,
    order_id: int,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_EXECUTE),
    db: AsyncSession = Depends(get_db),
) -> MaintenanceOrderDetailRead:
    return await start_maintenance_order(db, warehouse_id, order_id, principal.id)


@router.post("/maintenance-orders/{order_id}/wait-parts", response_model=MaintenanceOrderDetailRead)
async def wait_parts_maintenance_order_endpoint(
    warehouse_id: int,
    order_id: int,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_EXECUTE),
    db: AsyncSession = Depends(get_db),
) -> MaintenanceOrderDetailRead:
    return await wait_parts_maintenance_order(db, warehouse_id, order_id, principal.id)


@router.post(
    "/maintenance-orders/{order_id}/parts",
    response_model=MaintenanceOrderPartRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_maintenance_order_part_endpoint(
    warehouse_id: int,
    order_id: int,
    body: MaintenanceOrderPartCreate,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_EXECUTE),
    db: AsyncSession = Depends(get_db),
) -> MaintenanceOrderPartRead:
    return await run_with_retry(
        db,
        lambda: add_maintenance_order_part(db, warehouse_id, order_id, body, principal.id),
    )


@router.post("/maintenance-orders/{order_id}/complete", response_model=MaintenanceOrderDetailRead)
async def complete_maintenance_order_endpoint(
    warehouse_id: int,
    order_id: int,
    body: MaintenanceOrderCompleteRequest | None = None,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_EXECUTE),
    db: AsyncSession = Depends(get_db),
) -> MaintenanceOrderDetailRead:
    return await complete_maintenance_order(
        db, warehouse_id, order_id, body.resolution_note if body else None, principal.id
    )


@router.post("/maintenance-orders/{order_id}/verify", response_model=MaintenanceOrderDetailRead)
async def verify_maintenance_order_endpoint(
    warehouse_id: int,
    order_id: int,
    body: MaintenanceOrderVerifyRequest,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_VERIFY),
    db: AsyncSession = Depends(get_db),
) -> MaintenanceOrderDetailRead:
    return await verify_maintenance_order(db, warehouse_id, order_id, body, principal.id)


@router.post("/maintenance-orders/{order_id}/cancel", response_model=MaintenanceOrderDetailRead)
async def cancel_maintenance_order_endpoint(
    warehouse_id: int,
    order_id: int,
    body: MaintenanceOrderRejectCancelRequest,
    principal: Principal = require_warehouse_permission(Permission.MAINTENANCE_VERIFY),
    db: AsyncSession = Depends(get_db),
) -> MaintenanceOrderDetailRead:
    return await cancel_maintenance_order(
        db, warehouse_id, order_id, body.cancel_reason, principal.id
    )
