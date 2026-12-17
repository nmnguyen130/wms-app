from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_warehouse_permission
from app.core.database import get_db, run_with_retry
from app.core.pagination import Page, PageParams
from app.modules.inbound.schemas import (
    CloseShortPORequest,
    PurchaseOrderCreate,
    PurchaseOrderDetailRead,
    PurchaseOrderRead,
    PurchaseOrderUpdate,
    QcInspectRequest,
    ReceiptCreate,
    ReceiptDetailRead,
    ReceiptLineRead,
    ReceiptRead,
    ReceiveLineRequest,
)
from app.modules.inbound.services import (
    cancel_purchase_order,
    cancel_receipt,
    close_receipt,
    close_short_purchase_order,
    create_purchase_order,
    delete_purchase_order,
    get_purchase_order_detail,
    get_receipt_detail,
    inspect_receipt_line,
    issue_purchase_order,
    list_pending_qc,
    list_purchase_orders,
    list_receipts,
    open_receipt,
    receive_line,
    reverse_receipt_line,
    update_purchase_order,
)
from app.security.rbac import Permission, Principal

router = APIRouter(prefix="/warehouses/{warehouse_id}", tags=["inbound"])


@router.get("/purchase-orders", response_model=Page[PurchaseOrderRead])
async def list_pos_endpoint(
    warehouse_id: int,
    po_status: str | None = Query(None, alias="status"),
    supplier_id: int | None = Query(None),
    search: str | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.INBOUND_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[PurchaseOrderRead]:
    return await list_purchase_orders(
        db, warehouse_id, params, status=po_status, supplier_id=supplier_id, search=search
    )


@router.post(
    "/purchase-orders",
    response_model=PurchaseOrderDetailRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_po_endpoint(
    warehouse_id: int,
    body: PurchaseOrderCreate,
    principal: Principal = require_warehouse_permission(Permission.INBOUND_WRITE),
    db: AsyncSession = Depends(get_db),
) -> PurchaseOrderDetailRead:
    return await create_purchase_order(db, warehouse_id, body, principal.id)


@router.get("/purchase-orders/{po_id}", response_model=PurchaseOrderDetailRead)
async def get_po_endpoint(
    warehouse_id: int,
    po_id: int,
    _principal: Principal = require_warehouse_permission(Permission.INBOUND_READ),
    db: AsyncSession = Depends(get_db),
) -> PurchaseOrderDetailRead:
    return await get_purchase_order_detail(db, warehouse_id, po_id)


@router.patch("/purchase-orders/{po_id}", response_model=PurchaseOrderDetailRead)
async def update_po_endpoint(
    warehouse_id: int,
    po_id: int,
    body: PurchaseOrderUpdate,
    principal: Principal = require_warehouse_permission(Permission.INBOUND_WRITE),
    db: AsyncSession = Depends(get_db),
) -> PurchaseOrderDetailRead:
    return await update_purchase_order(db, warehouse_id, po_id, body, principal.id)


@router.delete("/purchase-orders/{po_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_po_endpoint(
    warehouse_id: int,
    po_id: int,
    principal: Principal = require_warehouse_permission(Permission.INBOUND_WRITE),
    db: AsyncSession = Depends(get_db),
) -> None:
    await delete_purchase_order(db, warehouse_id, po_id, principal.id)


@router.post("/purchase-orders/{po_id}/issue", response_model=PurchaseOrderDetailRead)
async def issue_po_endpoint(
    warehouse_id: int,
    po_id: int,
    principal: Principal = require_warehouse_permission(Permission.INBOUND_WRITE),
    db: AsyncSession = Depends(get_db),
) -> PurchaseOrderDetailRead:
    return await issue_purchase_order(db, warehouse_id, po_id, principal.id)


@router.post("/purchase-orders/{po_id}/close-short", response_model=PurchaseOrderDetailRead)
async def close_short_po_endpoint(
    warehouse_id: int,
    po_id: int,
    body: CloseShortPORequest,
    principal: Principal = require_warehouse_permission(Permission.INBOUND_WRITE),
    db: AsyncSession = Depends(get_db),
) -> PurchaseOrderDetailRead:
    return await close_short_purchase_order(db, warehouse_id, po_id, body.note, principal.id)


@router.post("/purchase-orders/{po_id}/cancel", response_model=PurchaseOrderDetailRead)
async def cancel_po_endpoint(
    warehouse_id: int,
    po_id: int,
    principal: Principal = require_warehouse_permission(Permission.INBOUND_WRITE),
    db: AsyncSession = Depends(get_db),
) -> PurchaseOrderDetailRead:
    return await cancel_purchase_order(db, warehouse_id, po_id, principal.id)


@router.get("/receipts", response_model=Page[ReceiptRead])
async def list_receipts_endpoint(
    warehouse_id: int,
    rec_status: str | None = Query(None, alias="status"),
    purchase_order_id: int | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.INBOUND_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[ReceiptRead]:
    return await list_receipts(
        db, warehouse_id, params, status=rec_status, purchase_order_id=purchase_order_id
    )


@router.post(
    "/receipts",
    response_model=ReceiptDetailRead,
    status_code=status.HTTP_201_CREATED,
)
async def open_receipt_endpoint(
    warehouse_id: int,
    body: ReceiptCreate,
    principal: Principal = require_warehouse_permission(Permission.INBOUND_RECEIVE),
    db: AsyncSession = Depends(get_db),
) -> ReceiptDetailRead:
    return await open_receipt(db, warehouse_id, body, principal.id)


@router.get("/receipts/{receipt_id}", response_model=ReceiptDetailRead)
async def get_receipt_endpoint(
    warehouse_id: int,
    receipt_id: int,
    _principal: Principal = require_warehouse_permission(Permission.INBOUND_READ),
    db: AsyncSession = Depends(get_db),
) -> ReceiptDetailRead:
    return await get_receipt_detail(db, warehouse_id, receipt_id)


@router.post(
    "/receipts/{receipt_id}/lines",
    response_model=ReceiptLineRead,
    status_code=status.HTTP_201_CREATED,
)
async def receive_line_endpoint(
    warehouse_id: int,
    receipt_id: int,
    body: ReceiveLineRequest,
    principal: Principal = require_warehouse_permission(Permission.INBOUND_RECEIVE),
    db: AsyncSession = Depends(get_db),
) -> ReceiptLineRead:
    return await run_with_retry(
        db,
        lambda: receive_line(db, warehouse_id, receipt_id, body, principal.id),
    )


@router.post(
    "/receipts/{receipt_id}/lines/{line_id}/reverse",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def reverse_receipt_line_endpoint(
    warehouse_id: int,
    receipt_id: int,
    line_id: int,
    principal: Principal = require_warehouse_permission(Permission.INBOUND_RECEIVE),
    db: AsyncSession = Depends(get_db),
) -> None:
    await reverse_receipt_line(db, warehouse_id, receipt_id, line_id, principal.id)


@router.post("/receipts/{receipt_id}/close", response_model=ReceiptDetailRead)
async def close_receipt_endpoint(
    warehouse_id: int,
    receipt_id: int,
    principal: Principal = require_warehouse_permission(Permission.INBOUND_RECEIVE),
    db: AsyncSession = Depends(get_db),
) -> ReceiptDetailRead:
    return await close_receipt(db, warehouse_id, receipt_id, principal.id)


@router.post("/receipts/{receipt_id}/cancel", response_model=ReceiptDetailRead)
async def cancel_receipt_endpoint(
    warehouse_id: int,
    receipt_id: int,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> ReceiptDetailRead:
    return await cancel_receipt(db, warehouse_id, receipt_id, principal.id)


@router.get("/qc/pending", response_model=Page[ReceiptLineRead])
async def list_pending_qc_endpoint(
    warehouse_id: int,
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.INBOUND_QC),
    db: AsyncSession = Depends(get_db),
) -> Page[ReceiptLineRead]:
    return await list_pending_qc(db, warehouse_id, params)


@router.post("/receipts/{receipt_id}/lines/{line_id}/qc", response_model=ReceiptLineRead)
async def inspect_receipt_line_endpoint(
    warehouse_id: int,
    receipt_id: int,
    line_id: int,
    body: QcInspectRequest,
    principal: Principal = require_warehouse_permission(Permission.INBOUND_QC),
    db: AsyncSession = Depends(get_db),
) -> ReceiptLineRead:
    return await run_with_retry(
        db,
        lambda: inspect_receipt_line(db, warehouse_id, receipt_id, line_id, body, principal.id),
    )
