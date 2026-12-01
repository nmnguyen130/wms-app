from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_permission
from app.core.database import get_db
from app.core.pagination import Page, PageParams, paginate
from app.modules.auth.model import User
from app.modules.inbound.schemas import (
    GoodsReceiptCreate,
    GoodsReceiptInspectRequest,
    GoodsReceiptResponse,
    PurchaseOrderCreate,
    PurchaseOrderResponse,
    PutawayCompleteRequest,
    PutawayTaskResponse,
)
from app.modules.inbound.service import InboundService
from app.security.permissions import Permission

router = APIRouter(tags=["inbound"])


@router.post("/purchase-orders", response_model=PurchaseOrderResponse, status_code=status.HTTP_201_CREATED)
async def create_po(
    data: PurchaseOrderCreate,
    current_user: User = Depends(require_permission(Permission.PO_WRITE)),
    db: AsyncSession = Depends(get_db),
) -> PurchaseOrderResponse:
    return PurchaseOrderResponse.model_validate(
        await InboundService(db).create_po(current_user, data)
    )


@router.get("/purchase-orders", response_model=Page[PurchaseOrderResponse])
async def list_pos(
    params: PageParams = Depends(),
    warehouse_id: UUID | None = Query(default=None),
    current_user: User = Depends(require_permission(Permission.PO_READ)),
    db: AsyncSession = Depends(get_db),
) -> Page[PurchaseOrderResponse]:
    items, total = await InboundService(db).list_pos(current_user, params, warehouse_id)
    return paginate([PurchaseOrderResponse.model_validate(x) for x in items], total, params)


@router.get("/purchase-orders/{po_id}", response_model=PurchaseOrderResponse)
async def get_po(
    po_id: UUID,
    current_user: User = Depends(require_permission(Permission.PO_READ)),
    db: AsyncSession = Depends(get_db),
) -> PurchaseOrderResponse:
    return PurchaseOrderResponse.model_validate(
        await InboundService(db).get_po(current_user, po_id)
    )


@router.post("/receipts", response_model=GoodsReceiptResponse, status_code=status.HTTP_201_CREATED)
async def create_receipt(
    data: GoodsReceiptCreate,
    current_user: User = Depends(require_permission(Permission.INBOUND_RECEIVE)),
    db: AsyncSession = Depends(get_db),
) -> GoodsReceiptResponse:
    return GoodsReceiptResponse.model_validate(
        await InboundService(db).create_receipt(current_user, data)
    )


@router.get("/receipts/{receipt_id}", response_model=GoodsReceiptResponse)
async def get_receipt(
    receipt_id: UUID,
    current_user: User = Depends(require_permission(Permission.INBOUND_RECEIVE)),
    db: AsyncSession = Depends(get_db),
) -> GoodsReceiptResponse:
    return GoodsReceiptResponse.model_validate(
        await InboundService(db).get_receipt(current_user, receipt_id)
    )


@router.post("/receipts/{receipt_id}/inspect", response_model=GoodsReceiptResponse)
async def inspect_receipt(
    receipt_id: UUID,
    data: GoodsReceiptInspectRequest,
    current_user: User = Depends(require_permission(Permission.INBOUND_QC)),
    db: AsyncSession = Depends(get_db),
) -> GoodsReceiptResponse:
    return GoodsReceiptResponse.model_validate(
        await InboundService(db).inspect_receipt(current_user, receipt_id, data)
    )


@router.post("/putaway-tasks/{task_id}/complete", response_model=PutawayTaskResponse)
async def complete_putaway(
    task_id: UUID,
    data: PutawayCompleteRequest,
    current_user: User = Depends(require_permission(Permission.INBOUND_PUTAWAY)),
    db: AsyncSession = Depends(get_db),
) -> PutawayTaskResponse:
    return PutawayTaskResponse.model_validate(
        await InboundService(db).complete_putaway(current_user, task_id, data.to_location_id)
    )
