from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_current_principal,
    require_system_admin,
    require_system_admin_or_warehouse_permission,
    require_warehouse_permission,
)
from app.core.database import get_db
from app.core.pagination import Page, PageParams
from app.modules.warehouses.schemas import WarehouseCreate, WarehouseRead, WarehouseUpdate
from app.modules.warehouses.service import (
    create_warehouse,
    get_warehouse,
    list_warehouses,
    update_warehouse,
)
from app.security.rbac import Permission, Principal

router = APIRouter(prefix="/warehouses", tags=["warehouses"])


@router.get("", response_model=Page[WarehouseRead])
async def list_warehouses_endpoint(
    is_active: bool | None = Query(None),
    params: PageParams = Depends(),
    principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> Page[WarehouseRead]:
    return await list_warehouses(db, principal, params, is_active=is_active)


@router.post("", response_model=WarehouseRead, status_code=status.HTTP_201_CREATED)
async def create_warehouse_endpoint(
    body: WarehouseCreate,
    principal: Principal = require_system_admin(),
    db: AsyncSession = Depends(get_db),
) -> WarehouseRead:
    wh = await create_warehouse(db, body, principal.id)
    return WarehouseRead.model_validate(wh)


@router.get("/{warehouse_id}", response_model=WarehouseRead)
async def get_warehouse_endpoint(
    warehouse_id: int,
    _principal: Principal = require_warehouse_permission(Permission.WAREHOUSE_READ),
    db: AsyncSession = Depends(get_db),
) -> WarehouseRead:
    wh = await get_warehouse(db, warehouse_id)
    return WarehouseRead.model_validate(wh)


@router.patch("/{warehouse_id}", response_model=WarehouseRead)
async def update_warehouse_endpoint(
    warehouse_id: int,
    body: WarehouseUpdate,
    principal: Principal = require_system_admin_or_warehouse_permission(Permission.WAREHOUSE_WRITE),
    db: AsyncSession = Depends(get_db),
) -> WarehouseRead:
    wh = await update_warehouse(db, warehouse_id, body, principal.id)
    return WarehouseRead.model_validate(wh)
