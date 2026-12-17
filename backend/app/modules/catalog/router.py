from datetime import date

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, require_global_master_write
from app.core.database import get_db
from app.core.pagination import Page, PageParams
from app.modules.catalog.schemas import (
    BarcodeLookupRead,
    CategoryCreate,
    CategoryRead,
    CategoryUpdate,
    LotCreate,
    LotRead,
    ProductCreate,
    ProductDetailRead,
    ProductRead,
    ProductUomCreate,
    ProductUomRead,
    ProductUomUpdate,
    ProductUpdate,
    UomCreate,
    UomRead,
)
from app.modules.catalog.service import (
    add_product_uom,
    create_category,
    create_lot,
    create_product,
    create_uom,
    delete_product_uom,
    get_lot,
    get_product_detail,
    list_categories,
    list_lots,
    list_products,
    list_uoms,
    lookup_by_barcode,
    update_category,
    update_product,
    update_product_uom,
)
from app.security.rbac import Permission, Principal, has_global_master_write

router = APIRouter(tags=["catalog"])


@router.get("/categories", response_model=Page[CategoryRead])
async def list_categories_endpoint(
    search: str | None = Query(None),
    is_active: bool | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> Page[CategoryRead]:
    return await list_categories(db, params, search=search, is_active=is_active)


@router.post("/categories", response_model=CategoryRead, status_code=status.HTTP_201_CREATED)
async def create_category_endpoint(
    body: CategoryCreate,
    principal: Principal = require_global_master_write(),
    db: AsyncSession = Depends(get_db),
) -> CategoryRead:
    cat = await create_category(db, body, principal.id)
    return CategoryRead.model_validate(cat)


@router.patch("/categories/{category_id}", response_model=CategoryRead)
async def update_category_endpoint(
    category_id: int,
    body: CategoryUpdate,
    principal: Principal = require_global_master_write(),
    db: AsyncSession = Depends(get_db),
) -> CategoryRead:
    cat = await update_category(db, category_id, body, principal.id)
    return CategoryRead.model_validate(cat)


@router.get("/uoms", response_model=list[UomRead])
async def list_uoms_endpoint(
    _principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> list[UomRead]:
    return await list_uoms(db)


@router.post("/uoms", response_model=UomRead, status_code=status.HTTP_201_CREATED)
async def create_uom_endpoint(
    body: UomCreate,
    principal: Principal = require_global_master_write(),
    db: AsyncSession = Depends(get_db),
) -> UomRead:
    uom = await create_uom(db, body, principal.id)
    return UomRead.model_validate(uom)


@router.get("/products", response_model=Page[ProductRead])
async def list_products_endpoint(
    search: str | None = Query(None),
    category_id: int | None = Query(None),
    requires_lot: bool | None = Query(None),
    requires_qc: bool | None = Query(None),
    is_active: bool | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> Page[ProductRead]:
    return await list_products(
        db,
        params,
        search=search,
        category_id=category_id,
        requires_lot=requires_lot,
        requires_qc=requires_qc,
        is_active=is_active,
    )


@router.get("/products/by-barcode/{barcode}", response_model=BarcodeLookupRead)
async def lookup_barcode_endpoint(
    barcode: str,
    _principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> BarcodeLookupRead:
    return await lookup_by_barcode(db, barcode)


@router.post("/products", response_model=ProductDetailRead, status_code=status.HTTP_201_CREATED)
async def create_product_endpoint(
    body: ProductCreate,
    principal: Principal = require_global_master_write(),
    db: AsyncSession = Depends(get_db),
) -> ProductDetailRead:
    return await create_product(db, body, principal.id)


@router.get("/products/{product_id}", response_model=ProductDetailRead)
async def get_product_endpoint(
    product_id: int,
    _principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> ProductDetailRead:
    return await get_product_detail(db, product_id)


@router.patch("/products/{product_id}", response_model=ProductRead)
async def update_product_endpoint(
    product_id: int,
    body: ProductUpdate,
    principal: Principal = require_global_master_write(),
    db: AsyncSession = Depends(get_db),
) -> ProductRead:
    prod = await update_product(db, product_id, body, principal.id)
    return ProductRead.model_validate(prod)


@router.post(
    "/products/{product_id}/uoms",
    response_model=ProductUomRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_product_uom_endpoint(
    product_id: int,
    body: ProductUomCreate,
    principal: Principal = require_global_master_write(),
    db: AsyncSession = Depends(get_db),
) -> ProductUomRead:
    pu = await add_product_uom(db, product_id, body, principal.id)
    return ProductUomRead.model_validate(pu)


@router.patch("/products/{product_id}/uoms/{uom_code}", response_model=ProductUomRead)
async def update_product_uom_endpoint(
    product_id: int,
    uom_code: str,
    body: ProductUomUpdate,
    principal: Principal = require_global_master_write(),
    db: AsyncSession = Depends(get_db),
) -> ProductUomRead:
    pu = await update_product_uom(db, product_id, uom_code, body, principal.id)
    return ProductUomRead.model_validate(pu)


@router.delete(
    "/products/{product_id}/uoms/{uom_code}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_product_uom_endpoint(
    product_id: int,
    uom_code: str,
    principal: Principal = require_global_master_write(),
    db: AsyncSession = Depends(get_db),
) -> None:
    await delete_product_uom(db, product_id, uom_code, principal.id)


@router.get("/lots", response_model=Page[LotRead])
async def list_lots_endpoint(
    product_id: int | None = Query(None),
    supplier_id: int | None = Query(None),
    expiring_before: date | None = Query(None),
    search: str | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> Page[LotRead]:
    return await list_lots(
        db,
        params,
        product_id=product_id,
        supplier_id=supplier_id,
        expiring_before=expiring_before,
        search=search,
    )


@router.post("/lots", response_model=LotRead, status_code=status.HTTP_201_CREATED)
async def create_lot_endpoint(
    body: LotCreate,
    principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> LotRead:
    from app.core.errors import ForbiddenError
    from app.security.rbac import ROLE_PERMISSIONS

    can_create = has_global_master_write(principal) or any(
        Permission.INBOUND_RECEIVE in ROLE_PERMISSIONS[r]
        for roles in principal.warehouse_roles.values()
        for r in roles
    )
    if not can_create:
        raise ForbiddenError("Insufficient permissions to create lots")
    lot = await create_lot(db, body, principal.id)
    return LotRead.model_validate(lot)


@router.get("/lots/{lot_id}", response_model=LotRead)
async def get_lot_endpoint(
    lot_id: int,
    _principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> LotRead:
    lot = await get_lot(db, lot_id)
    return LotRead.model_validate(lot)
