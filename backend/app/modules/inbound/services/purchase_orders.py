from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.catalog.models import Product
from app.modules.inbound.models import PurchaseOrder, PurchaseOrderLine, Receipt
from app.modules.inbound.schemas import (
    PurchaseOrderCreate,
    PurchaseOrderDetailRead,
    PurchaseOrderLineInput,
    PurchaseOrderLineRead,
    PurchaseOrderRead,
    PurchaseOrderUpdate,
    ReceiptRead,
)
from app.modules.partners.service import get_partner
from app.modules.warehouses.service import next_doc_code


async def get_po(
    db: AsyncSession, warehouse_id: int, po_id: int, *, lock: bool = False
) -> PurchaseOrder:
    stmt = select(PurchaseOrder).where(
        PurchaseOrder.warehouse_id == warehouse_id, PurchaseOrder.id == po_id
    )
    if lock:
        stmt = stmt.with_for_update()
    po = (await db.execute(stmt)).scalar_one_or_none()
    if po is None:
        raise NotFoundError(f"Purchase order {po_id} not found")
    return po


async def get_po_lines(db: AsyncSession, po_id: int) -> list[PurchaseOrderLine]:
    return list(
        (
            await db.execute(
                select(PurchaseOrderLine)
                .where(PurchaseOrderLine.purchase_order_id == po_id)
                .order_by(PurchaseOrderLine.line_no.asc())
            )
        )
        .scalars()
        .all()
    )


async def _validate_po_lines(db: AsyncSession, lines: list[PurchaseOrderLineInput]) -> None:
    for line in lines:
        prod = await db.get(Product, line.product_id)
        if prod is None or not prod.is_active:
            raise NotFoundError(f"Active product {line.product_id} not found")


async def refresh_po_status(db: AsyncSession, po: PurchaseOrder) -> None:
    lines = await get_po_lines(db, po.id)
    if all(line.received_qty >= line.ordered_qty for line in lines):
        po.status = "COMPLETED"
    elif any(line.received_qty > 0 for line in lines):
        po.status = "PARTIALLY_RECEIVED"
    else:
        po.status = "ISSUED"


async def list_purchase_orders(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    status: str | None = None,
    supplier_id: int | None = None,
    search: str | None = None,
) -> Page[PurchaseOrderRead]:
    stmt = select(PurchaseOrder).where(PurchaseOrder.warehouse_id == warehouse_id)
    if status is not None:
        stmt = stmt.where(PurchaseOrder.status == status)
    if supplier_id is not None:
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)
    if search:
        stmt = stmt.where(PurchaseOrder.code.ilike(f"%{search.strip()}%"))

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(PurchaseOrder.id.desc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([PurchaseOrderRead.model_validate(r) for r in rows], total, params)


async def get_purchase_order_detail(
    db: AsyncSession, warehouse_id: int, po_id: int
) -> PurchaseOrderDetailRead:
    po = await get_po(db, warehouse_id, po_id)
    lines = await get_po_lines(db, po.id)
    receipts = (
        (
            await db.execute(
                select(Receipt).where(Receipt.purchase_order_id == po.id).order_by(Receipt.id.asc())
            )
        )
        .scalars()
        .all()
    )
    base = PurchaseOrderRead.model_validate(po)
    return PurchaseOrderDetailRead(
        **base.model_dump(),
        lines=[PurchaseOrderLineRead.model_validate(line) for line in lines],
        receipts=[ReceiptRead.model_validate(r) for r in receipts],
    )


async def create_purchase_order(
    db: AsyncSession, warehouse_id: int, data: PurchaseOrderCreate, actor_id: int
) -> PurchaseOrderDetailRead:
    supplier = await get_partner(db, data.supplier_id)
    if not supplier.is_supplier or not supplier.is_active:
        raise BadRequestError("Partner is not an active supplier")
    await _validate_po_lines(db, data.lines)

    code = await next_doc_code(db, warehouse_id, "PO")
    po = PurchaseOrder(
        warehouse_id=warehouse_id,
        supplier_id=data.supplier_id,
        code=code,
        status="DRAFT",
        expected_date=data.expected_date,
        note=data.note,
        created_by=actor_id,
    )
    db.add(po)
    await db.flush()

    for idx, line in enumerate(data.lines, start=1):
        db.add(
            PurchaseOrderLine(
                warehouse_id=warehouse_id,
                purchase_order_id=po.id,
                line_no=idx,
                product_id=line.product_id,
                ordered_qty=line.ordered_qty,
                over_receipt_pct=line.over_receipt_pct,
                unit_price=line.unit_price,
            )
        )
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="purchase_order",
        entity_id=po.id,
        action="CREATE",
        warehouse_id=warehouse_id,
        to_status="DRAFT",
    )
    return await get_purchase_order_detail(db, warehouse_id, po.id)


async def update_purchase_order(
    db: AsyncSession, warehouse_id: int, po_id: int, data: PurchaseOrderUpdate, actor_id: int
) -> PurchaseOrderDetailRead:
    po = await get_po(db, warehouse_id, po_id, lock=True)
    if po.status != "DRAFT":
        raise ConflictError("Only DRAFT purchase orders can be updated")

    if data.supplier_id is not None:
        supplier = await get_partner(db, data.supplier_id)
        if not supplier.is_supplier or not supplier.is_active:
            raise BadRequestError("Partner is not an active supplier")
        po.supplier_id = data.supplier_id
    if data.expected_date is not None:
        po.expected_date = data.expected_date
    if data.note is not None:
        po.note = data.note

    if data.lines is not None:
        await _validate_po_lines(db, data.lines)
        for old in await get_po_lines(db, po.id):
            await db.delete(old)
        await db.flush()
        for idx, line in enumerate(data.lines, start=1):
            db.add(
                PurchaseOrderLine(
                    warehouse_id=warehouse_id,
                    purchase_order_id=po.id,
                    line_no=idx,
                    product_id=line.product_id,
                    ordered_qty=line.ordered_qty,
                    over_receipt_pct=line.over_receipt_pct,
                    unit_price=line.unit_price,
                )
            )
    await db.flush()
    return await get_purchase_order_detail(db, warehouse_id, po.id)


async def delete_purchase_order(
    db: AsyncSession, warehouse_id: int, po_id: int, actor_id: int
) -> None:
    po = await get_po(db, warehouse_id, po_id, lock=True)
    if po.status != "DRAFT":
        raise ConflictError("Only DRAFT purchase orders can be deleted")
    await db.delete(po)
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="purchase_order",
        entity_id=po_id,
        action="DELETE",
        warehouse_id=warehouse_id,
        from_status="DRAFT",
    )


async def issue_purchase_order(
    db: AsyncSession, warehouse_id: int, po_id: int, actor_id: int
) -> PurchaseOrderDetailRead:
    po = await get_po(db, warehouse_id, po_id, lock=True)
    if po.status != "DRAFT":
        raise ConflictError(f"Cannot issue PO in status {po.status}")
    lines = await get_po_lines(db, po.id)
    if not lines:
        raise BadRequestError("PO must have at least one line before issuing")

    po.status = "ISSUED"
    po.issued_by = actor_id
    po.issued_at = datetime.now(UTC)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="purchase_order",
        entity_id=po.id,
        action="ISSUE",
        warehouse_id=warehouse_id,
        from_status="DRAFT",
        to_status="ISSUED",
    )
    return await get_purchase_order_detail(db, warehouse_id, po.id)


async def close_short_purchase_order(
    db: AsyncSession, warehouse_id: int, po_id: int, note: str, actor_id: int
) -> PurchaseOrderDetailRead:
    po = await get_po(db, warehouse_id, po_id, lock=True)
    if po.status not in ("ISSUED", "PARTIALLY_RECEIVED"):
        raise ConflictError(f"Cannot close short PO in status {po.status}")
    prev = po.status
    po.status = "COMPLETED"
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="purchase_order",
        entity_id=po.id,
        action="CLOSE_SHORT",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="COMPLETED",
        details={"note": note},
    )
    return await get_purchase_order_detail(db, warehouse_id, po.id)


async def cancel_purchase_order(
    db: AsyncSession, warehouse_id: int, po_id: int, actor_id: int
) -> PurchaseOrderDetailRead:
    po = await get_po(db, warehouse_id, po_id, lock=True)
    if po.status not in ("DRAFT", "ISSUED"):
        raise ConflictError(f"Cannot cancel PO in status {po.status}")
    lines = await get_po_lines(db, po.id)
    if any(line.received_qty > 0 for line in lines):
        raise ConflictError("Cannot cancel PO with received quantities")

    prev = po.status
    po.status = "CANCELLED"
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="purchase_order",
        entity_id=po.id,
        action="CANCEL",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status="CANCELLED",
    )
    return await get_purchase_order_detail(db, warehouse_id, po.id)
