from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.pagination import PageParams
from app.modules.audit.service import record_audit
from app.modules.auth.model import User
from app.modules.inbound.model import (
    GoodsReceipt,
    GoodsReceiptLine,
    POStatus,
    PurchaseOrder,
    PurchaseOrderLine,
    PutawayStatus,
    PutawayTask,
    QCStatus,
    ReceiptStatus,
)
from app.modules.inbound.schemas import (
    GoodsReceiptCreate,
    GoodsReceiptInspectRequest,
    PurchaseOrderCreate,
)
from app.modules.inventory.model import MovementType, StockStatus
from app.modules.inventory.service import InventoryService
from app.modules.warehouses.model import Location
from app.security.permissions import enforce_warehouse_scope, is_super_admin, Role


class InboundService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.inv = InventoryService(db)

    async def _user_wh(self, user: User) -> list[UUID] | None:
        return await self.inv._user_warehouse_ids(user)

    async def create_po(self, user: User, data: PurchaseOrderCreate) -> PurchaseOrder:
        allowed = await self._user_wh(user)
        enforce_warehouse_scope(user.role, allowed, data.warehouse_id)

        code = f"PO-{datetime.now(UTC).strftime('%Y%m%d')}-{uuid4().hex[:6].upper()}"
        total = sum((ln.ordered_qty * ln.unit_price for ln in data.lines), Decimal("0"))
        po = PurchaseOrder(
            po_code=code,
            supplier_id=data.supplier_id,
            warehouse_id=data.warehouse_id,
            expected_date=data.expected_date,
            total_amount=total,
            created_by=user.id,
        )
        self.db.add(po)
        await self.db.flush()
        for ln in data.lines:
            self.db.add(
                PurchaseOrderLine(
                    purchase_order_id=po.id,
                    product_id=ln.product_id,
                    ordered_qty=ln.ordered_qty,
                    unit_price=ln.unit_price,
                )
            )
        await self.db.flush()
        await self.db.refresh(po)
        record_audit(
            self.db, actor_id=user.id, action="PO_CREATED",
            entity_type="PurchaseOrder", entity_id=po.id, details=code,
        )
        return po

    async def get_po(self, user: User, po_id: UUID) -> PurchaseOrder:
        po = await self.db.get(PurchaseOrder, po_id)
        if po is None:
            raise AppException.not_found("Purchase order not found")
        allowed = await self._user_wh(user)
        enforce_warehouse_scope(user.role, allowed, po.warehouse_id)
        return po

    async def list_pos(
        self, user: User, params: PageParams, warehouse_id: UUID | None = None
    ) -> tuple[list[PurchaseOrder], int]:
        allowed = await self._user_wh(user)
        stmt = select(PurchaseOrder)
        count_stmt = select(func.count()).select_from(PurchaseOrder)
        if allowed is not None:
            if not allowed:
                return [], 0
            stmt = stmt.where(PurchaseOrder.warehouse_id.in_(allowed))
            count_stmt = count_stmt.where(PurchaseOrder.warehouse_id.in_(allowed))
        if warehouse_id:
            enforce_warehouse_scope(user.role, allowed, warehouse_id)
            stmt = stmt.where(PurchaseOrder.warehouse_id == warehouse_id)
            count_stmt = count_stmt.where(PurchaseOrder.warehouse_id == warehouse_id)
        total = await self.db.scalar(count_stmt) or 0
        items = list(
            (
                await self.db.scalars(
                    stmt.order_by(PurchaseOrder.created_at.desc())
                    .offset(params.offset)
                    .limit(params.limit)
                )
            ).all()
        )
        return items, total

    async def create_receipt(self, user: User, data: GoodsReceiptCreate) -> GoodsReceipt:
        po = await self.get_po(user, data.purchase_order_id)
        if po.status in {POStatus.COMPLETED.value, POStatus.CANCELLED.value}:
            raise AppException.conflict(f"Cannot receive PO in status {po.status}")

        loc = await self.db.get(Location, data.receiving_location_id)
        if loc is None or loc.warehouse_id != po.warehouse_id:
            raise AppException.bad_request("Receiving location must belong to PO warehouse")

        po_lines = {ln.id: ln for ln in po.lines}
        code = f"GRN-{datetime.now(UTC).strftime('%Y%m%d')}-{uuid4().hex[:6].upper()}"
        grn = GoodsReceipt(
            receipt_code=code,
            purchase_order_id=po.id,
            warehouse_id=po.warehouse_id,
            receiving_location_id=data.receiving_location_id,
            received_by=user.id,
            note=data.note,
        )
        self.db.add(grn)
        await self.db.flush()

        for line_in in data.lines:
            po_line = po_lines.get(line_in.po_line_id)
            if po_line is None:
                raise AppException.bad_request(f"Invalid po_line_id {line_in.po_line_id}")
            remaining = po_line.ordered_qty - po_line.received_qty
            if line_in.received_qty > remaining:
                raise AppException.conflict(
                    f"Received qty exceeds remaining on PO line ({remaining})"
                )

            gr_line = GoodsReceiptLine(
                receipt_id=grn.id,
                po_line_id=po_line.id,
                product_id=po_line.product_id,
                lot_id=line_in.lot_id,
                received_qty=line_in.received_qty,
            )
            self.db.add(gr_line)
            po_line.received_qty += line_in.received_qty

            # Stock into receiving dock (QC_HOLD until inspect)
            await self.inv.post_movement(
                user,
                location_id=data.receiving_location_id,
                product_id=po_line.product_id,
                lot_id=line_in.lot_id,
                qty_change=line_in.received_qty,
                movement_type=MovementType.RECEIPT.value,
                reference_type="GRN",
                reference_code=code,
                reference_id=grn.id,
                status=StockStatus.QC_HOLD.value,
                note="Goods receipt",
            )

        # PO status
        if all(ln.received_qty >= ln.ordered_qty for ln in po.lines):
            po.status = POStatus.COMPLETED.value
        else:
            po.status = POStatus.PARTIALLY_RECEIVED.value

        await self.db.flush()
        await self.db.refresh(grn)
        record_audit(
            self.db, actor_id=user.id, action="GRN_CREATED",
            entity_type="GoodsReceipt", entity_id=grn.id, details=code,
        )
        return grn

    async def get_receipt(self, user: User, receipt_id: UUID) -> GoodsReceipt:
        grn = await self.db.get(GoodsReceipt, receipt_id)
        if grn is None:
            raise AppException.not_found("Goods receipt not found")
        allowed = await self._user_wh(user)
        enforce_warehouse_scope(user.role, allowed, grn.warehouse_id)
        return grn

    async def inspect_receipt(
        self, user: User, receipt_id: UUID, data: GoodsReceiptInspectRequest
    ) -> GoodsReceipt:
        grn = await self.get_receipt(user, receipt_id)
        if grn.status not in {ReceiptStatus.RECEIVING.value, ReceiptStatus.QC_DONE.value}:
            raise AppException.conflict(f"Cannot inspect receipt in status {grn.status}")

        by_id = {ln.id: ln for ln in grn.lines}
        for insp in data.inspections:
            line = by_id.get(insp.receipt_line_id)
            if line is None:
                raise AppException.bad_request(f"Invalid receipt_line_id {insp.receipt_line_id}")
            if insp.accepted_qty + insp.rejected_qty > line.received_qty:
                raise AppException.bad_request("accepted+rejected exceeds received_qty")
            line.accepted_qty = insp.accepted_qty
            line.rejected_qty = insp.rejected_qty
            line.qc_status = insp.qc_status.value
            line.qc_note = insp.qc_note

            # Move accepted from QC_HOLD → AVAILABLE at dock (same location)
            if insp.accepted_qty > 0:
                await self.inv.post_movement(
                    user,
                    location_id=grn.receiving_location_id,
                    product_id=line.product_id,
                    lot_id=line.lot_id,
                    qty_change=-insp.accepted_qty,
                    movement_type=MovementType.ADJUSTMENT.value,
                    reference_type="GRN_QC",
                    reference_code=grn.receipt_code,
                    reference_id=grn.id,
                    status=StockStatus.QC_HOLD.value,
                    note="QC accept out of hold",
                )
                await self.inv.post_movement(
                    user,
                    location_id=grn.receiving_location_id,
                    product_id=line.product_id,
                    lot_id=line.lot_id,
                    qty_change=insp.accepted_qty,
                    movement_type=MovementType.ADJUSTMENT.value,
                    reference_type="GRN_QC",
                    reference_code=grn.receipt_code,
                    reference_id=grn.id,
                    status=StockStatus.AVAILABLE.value,
                    note="QC accept to available",
                )
                # Putaway task for accepted qty
                self.db.add(
                    PutawayTask(
                        task_code=f"PA-{uuid4().hex[:10].upper()}",
                        receipt_id=grn.id,
                        receipt_line_id=line.id,
                        from_location_id=grn.receiving_location_id,
                        qty=insp.accepted_qty,
                    )
                )

            if insp.rejected_qty > 0:
                await self.inv.post_movement(
                    user,
                    location_id=grn.receiving_location_id,
                    product_id=line.product_id,
                    lot_id=line.lot_id,
                    qty_change=-insp.rejected_qty,
                    movement_type=MovementType.SCRAP.value,
                    reference_type="GRN_QC",
                    reference_code=grn.receipt_code,
                    reference_id=grn.id,
                    status=StockStatus.QC_HOLD.value,
                    note="QC reject",
                )

        grn.status = ReceiptStatus.QC_DONE.value
        await self.db.flush()
        await self.db.refresh(grn)
        return grn

    async def complete_putaway(
        self, user: User, task_id: UUID, to_location_id: UUID
    ) -> PutawayTask:
        task = await self.db.get(PutawayTask, task_id)
        if task is None:
            raise AppException.not_found("Putaway task not found")
        if task.status != PutawayStatus.PENDING.value:
            raise AppException.conflict(f"Putaway task status is {task.status}")

        grn = await self.get_receipt(user, task.receipt_id)
        line = next((ln for ln in grn.lines if ln.id == task.receipt_line_id), None)
        if line is None:
            raise AppException.not_found("Receipt line not found")

        to_loc = await self.db.get(Location, to_location_id)
        if to_loc is None or to_loc.warehouse_id != grn.warehouse_id:
            raise AppException.bad_request("Target location must be in same warehouse")

        # Transfer AVAILABLE dock → storage
        from app.modules.inventory.schemas import StockTransferRequest

        await self.inv.transfer(
            user,
            StockTransferRequest(
                product_id=line.product_id,
                lot_id=line.lot_id,
                from_location_id=task.from_location_id,
                to_location_id=to_location_id,
                qty=task.qty,
                note=f"Putaway {task.task_code}",
            ),
        )
        task.to_location_id = to_location_id
        task.status = PutawayStatus.COMPLETED.value
        task.completed_by = user.id

        # Complete GRN when all putaways done
        await self.db.refresh(grn)
        if grn.putaway_tasks and all(
            t.status == PutawayStatus.COMPLETED.value for t in grn.putaway_tasks
        ):
            grn.status = ReceiptStatus.COMPLETED.value
            grn.completed_at = datetime.now(UTC)

        await self.db.flush()
        return task
