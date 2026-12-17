from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_warehouse_permission
from app.core.database import get_db, run_with_retry
from app.core.pagination import Page, PageParams
from app.modules.returns.schemas import (
    ReturnApproveRequest,
    ReturnDispositionRequest,
    ReturnOrderCreate,
    ReturnOrderDetailRead,
    ReturnOrderLineRead,
    ReturnOrderRead,
    ReturnReceiveLineRequest,
    ReturnRejectCancelRequest,
)
from app.modules.returns.service import (
    allocate_supplier_return,
    approve_return_order,
    cancel_return_order,
    complete_return_order,
    create_return_order,
    dispatch_supplier_return,
    disposition_customer_return_line,
    get_return_order_detail,
    list_return_orders,
    receive_customer_return_line,
    reject_return_order,
)
from app.security.rbac import Permission, Principal

router = APIRouter(prefix="/warehouses/{warehouse_id}/returns", tags=["returns"])


@router.get("", response_model=Page[ReturnOrderRead])
async def list_returns_endpoint(
    warehouse_id: int,
    return_type: str | None = Query(None),
    ret_status: str | None = Query(None, alias="status"),
    partner_id: int | None = Query(None),
    sales_order_id: int | None = Query(None),
    receipt_id: int | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.RETURNS_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[ReturnOrderRead]:
    return await list_return_orders(
        db,
        warehouse_id,
        params,
        return_type=return_type,
        status=ret_status,
        partner_id=partner_id,
        sales_order_id=sales_order_id,
        receipt_id=receipt_id,
    )


@router.post("", response_model=ReturnOrderDetailRead, status_code=status.HTTP_201_CREATED)
async def create_return_endpoint(
    warehouse_id: int,
    body: ReturnOrderCreate,
    principal: Principal = require_warehouse_permission(Permission.RETURNS_WRITE),
    db: AsyncSession = Depends(get_db),
) -> ReturnOrderDetailRead:
    return await create_return_order(db, warehouse_id, body, principal.id)


@router.get("/{return_id}", response_model=ReturnOrderDetailRead)
async def get_return_endpoint(
    warehouse_id: int,
    return_id: int,
    _principal: Principal = require_warehouse_permission(Permission.RETURNS_READ),
    db: AsyncSession = Depends(get_db),
) -> ReturnOrderDetailRead:
    return await get_return_order_detail(db, warehouse_id, return_id)


@router.post("/{return_id}/approve", response_model=ReturnOrderDetailRead)
async def approve_return_endpoint(
    warehouse_id: int,
    return_id: int,
    body: ReturnApproveRequest | None = None,
    principal: Principal = require_warehouse_permission(Permission.RETURNS_APPROVE),
    db: AsyncSession = Depends(get_db),
) -> ReturnOrderDetailRead:
    return await approve_return_order(db, warehouse_id, return_id, body, principal.id)


@router.post("/{return_id}/reject", response_model=ReturnOrderDetailRead)
async def reject_return_endpoint(
    warehouse_id: int,
    return_id: int,
    body: ReturnRejectCancelRequest,
    principal: Principal = require_warehouse_permission(Permission.RETURNS_APPROVE),
    db: AsyncSession = Depends(get_db),
) -> ReturnOrderDetailRead:
    return await reject_return_order(db, warehouse_id, return_id, body.cancel_reason, principal.id)


@router.post("/{return_id}/cancel", response_model=ReturnOrderDetailRead)
async def cancel_return_endpoint(
    warehouse_id: int,
    return_id: int,
    body: ReturnRejectCancelRequest,
    principal: Principal = require_warehouse_permission(Permission.RETURNS_WRITE),
    db: AsyncSession = Depends(get_db),
) -> ReturnOrderDetailRead:
    return await cancel_return_order(db, warehouse_id, return_id, body.cancel_reason, principal)


@router.post("/{return_id}/lines/{line_id}/receive", response_model=ReturnOrderLineRead)
async def receive_return_line_endpoint(
    warehouse_id: int,
    return_id: int,
    line_id: int,
    body: ReturnReceiveLineRequest,
    principal: Principal = require_warehouse_permission(Permission.INBOUND_RECEIVE),
    db: AsyncSession = Depends(get_db),
) -> ReturnOrderLineRead:
    return await run_with_retry(
        db,
        lambda: receive_customer_return_line(
            db, warehouse_id, return_id, line_id, body, principal.id
        ),
    )


@router.post("/{return_id}/lines/{line_id}/disposition", response_model=ReturnOrderLineRead)
async def disposition_return_line_endpoint(
    warehouse_id: int,
    return_id: int,
    line_id: int,
    body: ReturnDispositionRequest,
    principal: Principal = require_warehouse_permission(Permission.INBOUND_QC),
    db: AsyncSession = Depends(get_db),
) -> ReturnOrderLineRead:
    return await run_with_retry(
        db,
        lambda: disposition_customer_return_line(
            db, warehouse_id, return_id, line_id, body, principal.id
        ),
    )


@router.post("/{return_id}/allocate", response_model=ReturnOrderDetailRead)
async def allocate_supplier_return_endpoint(
    warehouse_id: int,
    return_id: int,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> ReturnOrderDetailRead:
    return await run_with_retry(
        db, lambda: allocate_supplier_return(db, warehouse_id, return_id, principal.id)
    )


@router.post("/{return_id}/dispatch", response_model=ReturnOrderDetailRead)
async def dispatch_supplier_return_endpoint(
    warehouse_id: int,
    return_id: int,
    principal: Principal = require_warehouse_permission(Permission.OUTBOUND_SHIP),
    db: AsyncSession = Depends(get_db),
) -> ReturnOrderDetailRead:
    return await run_with_retry(
        db, lambda: dispatch_supplier_return(db, warehouse_id, return_id, principal.id)
    )


@router.post("/{return_id}/complete", response_model=ReturnOrderDetailRead)
async def complete_return_endpoint(
    warehouse_id: int,
    return_id: int,
    principal: Principal = require_warehouse_permission(Permission.RETURNS_APPROVE),
    db: AsyncSession = Depends(get_db),
) -> ReturnOrderDetailRead:
    return await complete_return_order(db, warehouse_id, return_id, principal.id)
