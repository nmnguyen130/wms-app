from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_permission
from app.core.database import get_db
from app.core.pagination import Page, PageParams, paginate
from app.modules.auth.model import User
from app.modules.catalog.schemas import (
    CategoryCreate,
    CategoryResponse,
    CategoryUpdate,
    ProductCreate,
    ProductResponse,
    ProductUpdate,
)
from app.modules.catalog.service import CatalogService
from app.security.permissions import Permission

router = APIRouter(tags=["catalog"])


@router.post("/categories", response_model=CategoryResponse, status_code=status.HTTP_201_CREATED)
async def create_category(
    data: CategoryCreate,
    current_user: User = Depends(require_permission(Permission.CATALOG_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> CategoryResponse:
    return CategoryResponse.model_validate(
        await CatalogService(db).create_category(current_user, data)
    )


@router.get("/categories", response_model=Page[CategoryResponse])
async def list_categories(
    params: PageParams = Depends(),
    is_active: bool | None = Query(default=None),
    _: User = Depends(require_permission(Permission.CATALOG_READ)),
    db: AsyncSession = Depends(get_db),
) -> Page[CategoryResponse]:
    items, total = await CatalogService(db).list_categories(params, is_active=is_active)
    return paginate([CategoryResponse.model_validate(c) for c in items], total, params)


@router.get("/categories/{category_id}", response_model=CategoryResponse)
async def get_category(
    category_id: UUID,
    _: User = Depends(require_permission(Permission.CATALOG_READ)),
    db: AsyncSession = Depends(get_db),
) -> CategoryResponse:
    return CategoryResponse.model_validate(await CatalogService(db).get_category(category_id))


@router.patch("/categories/{category_id}", response_model=CategoryResponse)
async def update_category(
    category_id: UUID,
    data: CategoryUpdate,
    current_user: User = Depends(require_permission(Permission.CATALOG_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> CategoryResponse:
    return CategoryResponse.model_validate(
        await CatalogService(db).update_category(current_user, category_id, data)
    )


@router.post("/products", response_model=ProductResponse, status_code=status.HTTP_201_CREATED)
async def create_product(
    data: ProductCreate,
    current_user: User = Depends(require_permission(Permission.CATALOG_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> ProductResponse:
    return ProductResponse.model_validate(
        await CatalogService(db).create_product(current_user, data)
    )


@router.get("/products", response_model=Page[ProductResponse])
async def list_products(
    params: PageParams = Depends(),
    category_id: UUID | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    q: str | None = Query(default=None),
    _: User = Depends(require_permission(Permission.CATALOG_READ)),
    db: AsyncSession = Depends(get_db),
) -> Page[ProductResponse]:
    items, total = await CatalogService(db).list_products(
        params, category_id=category_id, is_active=is_active, q=q
    )
    return paginate([ProductResponse.model_validate(p) for p in items], total, params)


@router.get("/products/{product_id}", response_model=ProductResponse)
async def get_product(
    product_id: UUID,
    _: User = Depends(require_permission(Permission.CATALOG_READ)),
    db: AsyncSession = Depends(get_db),
) -> ProductResponse:
    return ProductResponse.model_validate(await CatalogService(db).get_product(product_id))


@router.patch("/products/{product_id}", response_model=ProductResponse)
async def update_product(
    product_id: UUID,
    data: ProductUpdate,
    current_user: User = Depends(require_permission(Permission.CATALOG_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> ProductResponse:
    return ProductResponse.model_validate(
        await CatalogService(db).update_product(current_user, product_id, data)
    )
