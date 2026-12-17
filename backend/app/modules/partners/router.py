from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, require_global_master_write
from app.core.database import get_db
from app.core.pagination import Page, PageParams
from app.modules.partners.schemas import PartnerCreate, PartnerRead, PartnerUpdate
from app.modules.partners.service import (
    create_partner,
    get_partner,
    list_partners,
    update_partner,
)
from app.security.rbac import Principal

router = APIRouter(prefix="/partners", tags=["partners"])


@router.get("", response_model=Page[PartnerRead])
async def list_partners_endpoint(
    search: str | None = Query(None),
    is_supplier: bool | None = Query(None),
    is_customer: bool | None = Query(None),
    is_carrier: bool | None = Query(None),
    is_active: bool | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> Page[PartnerRead]:
    return await list_partners(
        db,
        params,
        search=search,
        is_supplier=is_supplier,
        is_customer=is_customer,
        is_carrier=is_carrier,
        is_active=is_active,
    )


@router.post("", response_model=PartnerRead, status_code=status.HTTP_201_CREATED)
async def create_partner_endpoint(
    body: PartnerCreate,
    principal: Principal = require_global_master_write(),
    db: AsyncSession = Depends(get_db),
) -> PartnerRead:
    partner = await create_partner(db, body, principal.id)
    return PartnerRead.model_validate(partner)


@router.get("/{partner_id}", response_model=PartnerRead)
async def get_partner_endpoint(
    partner_id: int,
    _principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> PartnerRead:
    partner = await get_partner(db, partner_id)
    return PartnerRead.model_validate(partner)


@router.patch("/{partner_id}", response_model=PartnerRead)
async def update_partner_endpoint(
    partner_id: int,
    body: PartnerUpdate,
    principal: Principal = require_global_master_write(),
    db: AsyncSession = Depends(get_db),
) -> PartnerRead:
    partner = await update_partner(db, partner_id, body, principal.id)
    return PartnerRead.model_validate(partner)
