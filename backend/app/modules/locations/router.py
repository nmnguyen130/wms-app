from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_warehouse_permission
from app.core.database import get_db
from app.core.pagination import Page, PageParams
from app.modules.locations.schemas import (
    LocationCreate,
    LocationRead,
    LocationTreeNode,
    LocationUpdate,
)
from app.modules.locations.service import (
    create_location,
    get_location,
    get_location_by_barcode,
    get_location_tree,
    list_locations,
    update_location,
)
from app.security.rbac import Permission, Principal

router = APIRouter(prefix="/warehouses/{warehouse_id}/locations", tags=["locations"])


@router.get("", response_model=Page[LocationRead])
async def list_locations_endpoint(
    warehouse_id: int,
    location_type: str | None = Query(None),
    parent_id: int | None = Query(None),
    is_pickable: bool | None = Query(None),
    can_store_inventory: bool | None = Query(None),
    is_active: bool | None = Query(None),
    search: str | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.MASTER_DATA_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[LocationRead]:
    return await list_locations(
        db,
        warehouse_id,
        params,
        location_type=location_type,
        parent_id=parent_id,
        is_pickable=is_pickable,
        can_store_inventory=can_store_inventory,
        is_active=is_active,
        search=search,
    )


@router.get("/tree", response_model=list[LocationTreeNode])
async def get_location_tree_endpoint(
    warehouse_id: int,
    _principal: Principal = require_warehouse_permission(Permission.MASTER_DATA_READ),
    db: AsyncSession = Depends(get_db),
) -> list[LocationTreeNode]:
    return await get_location_tree(db, warehouse_id)


@router.get("/by-barcode/{barcode}", response_model=LocationRead)
async def get_location_by_barcode_endpoint(
    warehouse_id: int,
    barcode: str,
    _principal: Principal = require_warehouse_permission(Permission.MASTER_DATA_READ),
    db: AsyncSession = Depends(get_db),
) -> LocationRead:
    loc = await get_location_by_barcode(db, warehouse_id, barcode)
    return LocationRead.model_validate(loc)


@router.post("", response_model=LocationRead, status_code=status.HTTP_201_CREATED)
async def create_location_endpoint(
    warehouse_id: int,
    body: LocationCreate,
    principal: Principal = require_warehouse_permission(Permission.MASTER_DATA_WRITE),
    db: AsyncSession = Depends(get_db),
) -> LocationRead:
    loc = await create_location(db, warehouse_id, body, principal.id)
    return LocationRead.model_validate(loc)


@router.get("/{location_id}", response_model=LocationRead)
async def get_location_endpoint(
    warehouse_id: int,
    location_id: int,
    _principal: Principal = require_warehouse_permission(Permission.MASTER_DATA_READ),
    db: AsyncSession = Depends(get_db),
) -> LocationRead:
    loc = await get_location(db, warehouse_id, location_id)
    return LocationRead.model_validate(loc)


@router.patch("/{location_id}", response_model=LocationRead)
async def update_location_endpoint(
    warehouse_id: int,
    location_id: int,
    body: LocationUpdate,
    principal: Principal = require_warehouse_permission(Permission.MASTER_DATA_WRITE),
    db: AsyncSession = Depends(get_db),
) -> LocationRead:
    loc = await update_location(db, warehouse_id, location_id, body, principal.id)
    return LocationRead.model_validate(loc)
