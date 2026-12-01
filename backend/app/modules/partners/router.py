from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_permission
from app.core.database import get_db
from app.core.pagination import Page, PageParams, paginate
from app.modules.auth.model import User
from app.modules.partners.model import PartnerType
from app.modules.partners.schemas import PartnerCreate, PartnerResponse, PartnerUpdate
from app.modules.partners.service import PartnerService
from app.security.permissions import Permission

router = APIRouter(prefix="/partners", tags=["partners"])


@router.post("", response_model=PartnerResponse, status_code=status.HTTP_201_CREATED)
async def create_partner(
    data: PartnerCreate,
    current_user: User = Depends(require_permission(Permission.PARTNERS_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> PartnerResponse:
    return PartnerResponse.model_validate(await PartnerService(db).create(current_user, data))


@router.get("", response_model=Page[PartnerResponse])
async def list_partners(
    params: PageParams = Depends(),
    partner_type: PartnerType | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    _: User = Depends(require_permission(Permission.PARTNERS_READ)),
    db: AsyncSession = Depends(get_db),
) -> Page[PartnerResponse]:
    items, total = await PartnerService(db).list(
        params,
        partner_type=partner_type.value if partner_type else None,
        is_active=is_active,
    )
    return paginate([PartnerResponse.model_validate(p) for p in items], total, params)


@router.get("/{partner_id}", response_model=PartnerResponse)
async def get_partner(
    partner_id: UUID,
    _: User = Depends(require_permission(Permission.PARTNERS_READ)),
    db: AsyncSession = Depends(get_db),
) -> PartnerResponse:
    return PartnerResponse.model_validate(await PartnerService(db).get(partner_id))


@router.patch("/{partner_id}", response_model=PartnerResponse)
async def update_partner(
    partner_id: UUID,
    data: PartnerUpdate,
    current_user: User = Depends(require_permission(Permission.PARTNERS_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> PartnerResponse:
    return PartnerResponse.model_validate(
        await PartnerService(db).update(current_user, partner_id, data)
    )


@router.delete("/{partner_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_partner(
    partner_id: UUID,
    current_user: User = Depends(require_permission(Permission.PARTNERS_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await PartnerService(db).delete(current_user, partner_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
