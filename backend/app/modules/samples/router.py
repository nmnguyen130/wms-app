from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_permission
from app.core.database import get_db
from app.core.pagination import Page, PageParams, paginate
from app.modules.auth.model import User
from app.modules.samples.schemas import (
    SampleCreate,
    SampleDisposeRequest,
    SampleLoanCreate,
    SampleLoanResponse,
    SampleLoanReturnRequest,
    SampleResponse,
)
from app.modules.samples.service import SampleService
from app.security.permissions import Permission

router = APIRouter(prefix="/samples", tags=["samples"])


@router.post("", response_model=SampleResponse, status_code=status.HTTP_201_CREATED)
async def create_sample(
    data: SampleCreate,
    current_user: User = Depends(require_permission(Permission.SAMPLE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> SampleResponse:
    return SampleResponse.model_validate(await SampleService(db).create(current_user, data))


@router.get("", response_model=Page[SampleResponse])
async def list_samples(
    params: PageParams = Depends(),
    warehouse_id: UUID | None = Query(default=None),
    status: str | None = Query(default=None),
    current_user: User = Depends(require_permission(Permission.SAMPLE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> Page[SampleResponse]:
    items, total = await SampleService(db).list(
        current_user, params, warehouse_id=warehouse_id, status=status
    )
    return paginate([SampleResponse.model_validate(x) for x in items], total, params)


@router.get("/{sample_id}", response_model=SampleResponse)
async def get_sample(
    sample_id: UUID,
    current_user: User = Depends(require_permission(Permission.SAMPLE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> SampleResponse:
    return SampleResponse.model_validate(await SampleService(db).get(current_user, sample_id))


@router.post("/{sample_id}/checkout", response_model=SampleLoanResponse)
async def checkout_sample(
    sample_id: UUID,
    data: SampleLoanCreate,
    current_user: User = Depends(require_permission(Permission.SAMPLE_LOAN)),
    db: AsyncSession = Depends(get_db),
) -> SampleLoanResponse:
    return SampleLoanResponse.model_validate(
        await SampleService(db).checkout(current_user, sample_id, data)
    )


@router.post("/loans/{loan_id}/return", response_model=SampleLoanResponse)
async def return_loan(
    loan_id: UUID,
    data: SampleLoanReturnRequest,
    current_user: User = Depends(require_permission(Permission.SAMPLE_LOAN)),
    db: AsyncSession = Depends(get_db),
) -> SampleLoanResponse:
    return SampleLoanResponse.model_validate(
        await SampleService(db).return_loan(current_user, loan_id, data)
    )


@router.post("/{sample_id}/dispose", response_model=SampleResponse)
async def dispose_sample(
    sample_id: UUID,
    data: SampleDisposeRequest,
    current_user: User = Depends(require_permission(Permission.SAMPLE_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> SampleResponse:
    return SampleResponse.model_validate(
        await SampleService(db).dispose(current_user, sample_id, data)
    )
