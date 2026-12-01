from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_permission
from app.core.database import get_db
from app.core.pagination import Page, PageParams, paginate
from app.modules.auth.model import User
from app.modules.outbound.schemas import (
    AllocateOrderRequest,
    PickTaskCompleteRequest,
    PickTaskResponse,
    SalesOrderCreate,
    SalesOrderResponse,
    ShipmentCreate,
    ShipmentResponse,
)
from app.modules.outbound.service import OutboundService
from app.security.permissions import Permission

router = APIRouter(tags=["outbound"])


@router.post("/sales-orders", response_model=SalesOrderResponse, status_code=status.HTTP_201_CREATED)
async def create_so(
    data: SalesOrderCreate,
    current_user: User = Depends(require_permission(Permission.SO_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> SalesOrderResponse:
    return SalesOrderResponse.model_validate(
        await OutboundService(db).create_so(current_user, data)
    )


@router.get("/sales-orders", response_model=Page[SalesOrderResponse])
async def list_sos(
    params: PageParams = Depends(),
    warehouse_id: UUID | None = Query(default=None),
    current_user: User = Depends(require_permission(Permission.SO_READ)),
    db: AsyncSession = Depends(get_db),
) -> Page[SalesOrderResponse]:
    items, total = await OutboundService(db).list_sos(current_user, params, warehouse_id)
    return paginate([SalesOrderResponse.model_validate(x) for x in items], total, params)


@router.get("/sales-orders/{so_id}", response_model=SalesOrderResponse)
async def get_so(
    so_id: UUID,
    current_user: User = Depends(require_permission(Permission.SO_READ)),
    db: AsyncSession = Depends(get_db),
) -> SalesOrderResponse:
    return SalesOrderResponse.model_validate(
        await OutboundService(db).get_so(current_user, so_id)
    )


@router.post("/sales-orders/{so_id}/allocate", response_model=SalesOrderResponse)
async def allocate_so(
    so_id: UUID,
    data: AllocateOrderRequest | None = None,
    current_user: User = Depends(require_permission(Permission.OUTBOUND_PICK)),
    db: AsyncSession = Depends(get_db),
) -> SalesOrderResponse:
    return SalesOrderResponse.model_validate(
        await OutboundService(db).allocate(
            current_user, so_id, data or AllocateOrderRequest()
        )
    )


@router.post("/pick-tasks/{task_id}/complete", response_model=PickTaskResponse)
async def complete_pick(
    task_id: UUID,
    data: PickTaskCompleteRequest,
    current_user: User = Depends(require_permission(Permission.OUTBOUND_PICK)),
    db: AsyncSession = Depends(get_db),
) -> PickTaskResponse:
    return PickTaskResponse.model_validate(
        await OutboundService(db).complete_pick(current_user, task_id, data)
    )


@router.post("/shipments", response_model=ShipmentResponse, status_code=status.HTTP_201_CREATED)
async def create_shipment(
    data: ShipmentCreate,
    current_user: User = Depends(require_permission(Permission.OUTBOUND_SHIP)),
    db: AsyncSession = Depends(get_db),
) -> ShipmentResponse:
    return ShipmentResponse.model_validate(
        await OutboundService(db).create_shipment(current_user, data)
    )


@router.post("/shipments/{shipment_id}/ship", response_model=ShipmentResponse)
async def ship(
    shipment_id: UUID,
    current_user: User = Depends(require_permission(Permission.OUTBOUND_SHIP)),
    db: AsyncSession = Depends(get_db),
) -> ShipmentResponse:
    return ShipmentResponse.model_validate(
        await OutboundService(db).ship(current_user, shipment_id)
    )


@router.get("/shipments/{shipment_id}", response_model=ShipmentResponse)
async def get_shipment(
    shipment_id: UUID,
    current_user: User = Depends(require_permission(Permission.SO_READ)),
    db: AsyncSession = Depends(get_db),
) -> ShipmentResponse:
    return ShipmentResponse.model_validate(
        await OutboundService(db).get_shipment(current_user, shipment_id)
    )
