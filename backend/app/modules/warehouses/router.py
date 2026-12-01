from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_permission
from app.core.database import get_db
from app.core.pagination import Page, PageParams, paginate
from app.modules.auth.model import User
from app.modules.warehouses.schemas import (
    LocationCreate,
    LocationResponse,
    LocationTreeNode,
    LocationUpdate,
    WarehouseCreate,
    WarehouseResponse,
    WarehouseUpdate,
)
from app.modules.warehouses.service import WarehouseService
from app.security.permissions import Permission

router = APIRouter(tags=["warehouses"])


def _to_location_response(loc, parent_codes: dict[UUID, str]) -> LocationResponse:
    return LocationResponse(
        id=loc.id,
        warehouse_id=loc.warehouse_id,
        parent_id=loc.parent_id,
        parent_code=parent_codes.get(loc.parent_id) if loc.parent_id else None,
        code=loc.code,
        name=loc.name,
        barcode=loc.barcode,
        zone_type=loc.zone_type,
        can_store_inventory=loc.can_store_inventory,
        max_capacity=loc.max_capacity,
        is_active=loc.is_active,
        created_at=loc.created_at,
    )


@router.post("/warehouses", response_model=WarehouseResponse, status_code=status.HTTP_201_CREATED)
async def create_warehouse(
    data: WarehouseCreate,
    current_user: User = Depends(require_permission(Permission.WAREHOUSE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> WarehouseResponse:
    wh = await WarehouseService(db).create_warehouse(current_user, data)
    return WarehouseResponse.model_validate(wh)


@router.get("/warehouses", response_model=Page[WarehouseResponse])
async def list_warehouses(
    params: PageParams = Depends(),
    current_user: User = Depends(require_permission(Permission.WAREHOUSE_READ)),
    db: AsyncSession = Depends(get_db),
) -> Page[WarehouseResponse]:
    items, total = await WarehouseService(db).list_warehouses(current_user, params)
    return paginate([WarehouseResponse.model_validate(w) for w in items], total, params)


@router.get("/warehouses/{warehouse_id}", response_model=WarehouseResponse)
async def get_warehouse(
    warehouse_id: UUID,
    current_user: User = Depends(require_permission(Permission.WAREHOUSE_READ)),
    db: AsyncSession = Depends(get_db),
) -> WarehouseResponse:
    wh = await WarehouseService(db).get_warehouse(current_user, warehouse_id)
    return WarehouseResponse.model_validate(wh)


@router.patch("/warehouses/{warehouse_id}", response_model=WarehouseResponse)
async def update_warehouse(
    warehouse_id: UUID,
    data: WarehouseUpdate,
    current_user: User = Depends(require_permission(Permission.WAREHOUSE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> WarehouseResponse:
    wh = await WarehouseService(db).update_warehouse(current_user, warehouse_id, data)
    return WarehouseResponse.model_validate(wh)


@router.post(
    "/warehouses/{warehouse_id}/locations",
    response_model=LocationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_warehouse_location(
    warehouse_id: UUID,
    data: LocationCreate,
    current_user: User = Depends(require_permission(Permission.WAREHOUSE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> LocationResponse:
    data.warehouse_id = warehouse_id
    svc = WarehouseService(db)
    loc = await svc.create_location(current_user, data)
    parent_codes = await svc.parent_code_map([loc])
    return _to_location_response(loc, parent_codes)


@router.get(
    "/warehouses/{warehouse_id}/locations",
    response_model=Page[LocationResponse],
)
async def list_warehouse_locations(
    warehouse_id: UUID,
    params: PageParams = Depends(),
    zone_type: str | None = Query(default=None),
    parent_id: UUID | None = Query(default=None),
    current_user: User = Depends(require_permission(Permission.WAREHOUSE_READ)),
    db: AsyncSession = Depends(get_db),
) -> Page[LocationResponse]:
    svc = WarehouseService(db)
    items, total = await svc.list_locations(
        current_user, params, warehouse_id=warehouse_id, zone_type=zone_type, parent_id=parent_id
    )
    parent_codes = await svc.parent_code_map(items)
    return paginate([_to_location_response(loc, parent_codes) for loc in items], total, params)


@router.get(
    "/warehouses/{warehouse_id}/locations/tree",
    response_model=list[LocationTreeNode],
)
async def location_tree(
    warehouse_id: UUID,
    active_only: bool = Query(default=True),
    current_user: User = Depends(require_permission(Permission.WAREHOUSE_READ)),
    db: AsyncSession = Depends(get_db),
) -> list[LocationTreeNode]:
    return await WarehouseService(db).location_tree(
        current_user, warehouse_id, active_only=active_only
    )


@router.get("/locations/{location_id}", response_model=LocationResponse)
async def get_location(
    location_id: UUID,
    current_user: User = Depends(require_permission(Permission.WAREHOUSE_READ)),
    db: AsyncSession = Depends(get_db),
) -> LocationResponse:
    svc = WarehouseService(db)
    loc = await svc.get_location(current_user, location_id)
    parent_codes = await svc.parent_code_map([loc])
    return _to_location_response(loc, parent_codes)


@router.patch("/locations/{location_id}", response_model=LocationResponse)
async def update_location(
    location_id: UUID,
    data: LocationUpdate,
    current_user: User = Depends(require_permission(Permission.WAREHOUSE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> LocationResponse:
    svc = WarehouseService(db)
    loc = await svc.update_location(current_user, location_id, data)
    parent_codes = await svc.parent_code_map([loc])
    return _to_location_response(loc, parent_codes)
