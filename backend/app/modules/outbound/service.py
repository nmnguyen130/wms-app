from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.pagination import PageParams
from app.modules.audit.service import record_audit
from app.modules.auth.model import User
from app.modules.inventory.model import MovementType, StockBalance
from app.modules.inventory.service import InventoryService
from app.modules.outbound.model import (
    SO_TRANSITIONS,
    PickTask,
    PickTaskLine,
    PickTaskStatus,
    SOStatus,
    SalesOrder,
    SalesOrderLine,
    Shipment,
    ShipmentStatus,
)
from app.modules.outbound.schemas import (
    AllocateOrderRequest,
    PickTaskCompleteRequest,
    SalesOrderCreate,
    ShipmentCreate,
)
from app.security.permissions import enforce_warehouse_scope


class OutboundService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.inv = InventoryService(db)

    async def create_so(self, user: User, data: SalesOrderCreate) -> SalesOrder:
        allowed = await self.inv._user_warehouse_ids(user)
        enforce_warehouse_scope(user.role, allowed, data.warehouse_id)

        code = f"SO-{datetime.now(UTC).strftime('%Y%m%d')}-{uuid4().hex[:6].upper()}"
        total = sum((ln.ordered_qty * ln.unit_price for ln in data.lines), Decimal("0"))
        so = SalesOrder(
            so_code=code,
            customer_id=data.customer_id,
            warehouse_id=data.warehouse_id,
            total_amount=total,
            created_by=user.id,
        )
        self.db.add(so)
        await self.db.flush()
        for ln in data.lines:
            self.db.add(
                SalesOrderLine(
                    sales_order_id=so.id,
                    product_id=ln.product_id,
                    ordered_qty=ln.ordered_qty,
                    unit_price=ln.unit_price,
                )
            )
        await self.db.flush()
        await self.db.refresh(so)
        record_audit(
            self.db, actor_id=user.id, action="SO_CREATED",
            entity_type="SalesOrder", entity_id=so.id, details=code,
        )
        return so

    async def get_so(self, user: User, so_id: UUID) -> SalesOrder:
        so = await self.db.get(SalesOrder, so_id)
        if so is None:
            raise AppException.not_found("Sales order not found")
        allowed = await self.inv._user_warehouse_ids(user)
        enforce_warehouse_scope(user.role, allowed, so.warehouse_id)
        return so

    async def list_sos(
        self, user: User, params: PageParams, warehouse_id: UUID | None = None
    ) -> tuple[list[SalesOrder], int]:
        allowed = await self.inv._user_warehouse_ids(user)
        stmt = select(SalesOrder)
        count_stmt = select(func.count()).select_from(SalesOrder)
        if allowed is not None:
            if not allowed:
                return [], 0
            stmt = stmt.where(SalesOrder.warehouse_id.in_(allowed))
            count_stmt = count_stmt.where(SalesOrder.warehouse_id.in_(allowed))
        if warehouse_id:
            enforce_warehouse_scope(user.role, allowed, warehouse_id)
            stmt = stmt.where(SalesOrder.warehouse_id == warehouse_id)
            count_stmt = count_stmt.where(SalesOrder.warehouse_id == warehouse_id)
        total = await self.db.scalar(count_stmt) or 0
        items = list(
            (
                await self.db.scalars(
                    stmt.order_by(SalesOrder.created_at.desc())
                    .offset(params.offset)
                    .limit(params.limit)
                )
            ).all()
        )
        return items, total

    async def allocate(
        self, user: User, so_id: UUID, data: AllocateOrderRequest
    ) -> SalesOrder:
        so = await self.get_so(user, so_id)
        if SOStatus.ALLOCATED.value not in SO_TRANSITIONS.get(so.status, set()):
            raise AppException.conflict(f"Cannot allocate SO in status {so.status}")

        task = PickTask(
            task_code=f"PICK-{uuid4().hex[:10].upper()}",
            sales_order_id=so.id,
            warehouse_id=so.warehouse_id,
            assigned_to=data.assigned_picker_id,
        )
        self.db.add(task)
        await self.db.flush()

        for so_line in so.lines:
            need = so_line.ordered_qty - so_line.reserved_qty
            if need <= 0:
                continue
            picks = await self.inv.find_available_balances(
                warehouse_id=so.warehouse_id,
                product_id=so_line.product_id,
                qty_needed=need,
            )
            reserved = Decimal("0")
            for bal, take in picks:
                await self.inv.reserve(
                    user,
                    balance=bal,
                    qty=take,
                    reference_type="SO",
                    reference_code=so.so_code,
                    reference_id=so.id,
                )
                self.db.add(
                    PickTaskLine(
                        pick_task_id=task.id,
                        so_line_id=so_line.id,
                        stock_balance_id=bal.id,
                        requested_qty=take,
                    )
                )
                reserved += take
            so_line.reserved_qty += reserved

        so.status = SOStatus.ALLOCATED.value
        await self.db.flush()
        await self.db.refresh(so)
        record_audit(
            self.db, actor_id=user.id, action="SO_ALLOCATED",
            entity_type="SalesOrder", entity_id=so.id,
        )
        return so

    async def complete_pick(
        self, user: User, task_id: UUID, data: PickTaskCompleteRequest
    ) -> PickTask:
        task = await self.db.get(PickTask, task_id)
        if task is None:
            raise AppException.not_found("Pick task not found")
        if task.status != PickTaskStatus.ASSIGNED.value:
            raise AppException.conflict(f"Pick task status is {task.status}")

        so = await self.get_so(user, task.sales_order_id)
        by_id = {ln.id: ln for ln in task.lines}

        for conf in data.lines:
            line = by_id.get(conf.pick_line_id)
            if line is None:
                raise AppException.bad_request(f"Invalid pick_line_id {conf.pick_line_id}")
            if conf.picked_qty > line.requested_qty:
                raise AppException.bad_request("picked_qty exceeds requested")
            line.picked_qty = conf.picked_qty

            # Short pick: release unpicked reserve
            short = line.requested_qty - conf.picked_qty
            bal = await self.db.get(StockBalance, line.stock_balance_id, with_for_update=True)
            if bal is None:
                raise AppException.not_found("Stock balance not found")
            if short > 0:
                await self.inv.release_reserve(
                    user,
                    balance=bal,
                    qty=short,
                    reference_type="PICK",
                    reference_code=task.task_code,
                    reference_id=task.id,
                )

        task.status = PickTaskStatus.COMPLETED.value
        task.completed_at = datetime.now(UTC)
        so.status = SOStatus.PICKED.value
        await self.db.flush()
        await self.db.refresh(task)
        return task

    async def create_shipment(self, user: User, data: ShipmentCreate) -> Shipment:
        so = await self.get_so(user, data.sales_order_id)
        if so.status != SOStatus.PICKED.value:
            raise AppException.conflict("SO must be PICKED before shipment")

        task = await self.db.get(PickTask, data.pick_task_id)
        if task is None or task.sales_order_id != so.id:
            raise AppException.bad_request("Invalid pick task for this SO")
        if task.status != PickTaskStatus.COMPLETED.value:
            raise AppException.conflict("Pick task must be completed")

        code = f"SHP-{uuid4().hex[:10].upper()}"
        shipment = Shipment(
            shipment_code=code,
            sales_order_id=so.id,
            pick_task_id=task.id,
            warehouse_id=so.warehouse_id,
            carrier=data.carrier,
            tracking_number=data.tracking_number,
        )
        self.db.add(shipment)
        await self.db.flush()
        return shipment

    async def ship(self, user: User, shipment_id: UUID) -> Shipment:
        shipment = await self.db.get(Shipment, shipment_id)
        if shipment is None:
            raise AppException.not_found("Shipment not found")
        if shipment.status != ShipmentStatus.READY.value:
            raise AppException.conflict(f"Shipment status is {shipment.status}")

        so = await self.get_so(user, shipment.sales_order_id)
        task = await self.db.get(PickTask, shipment.pick_task_id)
        if task is None:
            raise AppException.not_found("Pick task not found")

        so_lines = {ln.id: ln for ln in so.lines}
        for line in task.lines:
            if line.picked_qty <= 0:
                continue
            bal = await self.db.get(StockBalance, line.stock_balance_id, with_for_update=True)
            if bal is None:
                raise AppException.not_found("Stock balance not found")
            await self.inv.consume_reserved(
                user,
                balance=bal,
                qty=line.picked_qty,
                movement_type=MovementType.SHIP.value,
                reference_type="SHIPMENT",
                reference_code=shipment.shipment_code,
                reference_id=shipment.id,
                note="Ship",
            )
            so_line = so_lines.get(line.so_line_id)
            if so_line:
                so_line.shipped_qty += line.picked_qty

        shipment.status = ShipmentStatus.SHIPPED.value
        shipment.shipped_by = user.id
        shipment.shipped_at = datetime.now(UTC)
        so.status = SOStatus.SHIPPED.value
        await self.db.flush()
        record_audit(
            self.db, actor_id=user.id, action="SO_SHIPPED",
            entity_type="SalesOrder", entity_id=so.id, details=shipment.shipment_code,
        )
        return shipment

    async def get_shipment(self, user: User, shipment_id: UUID) -> Shipment:
        shipment = await self.db.get(Shipment, shipment_id)
        if shipment is None:
            raise AppException.not_found("Shipment not found")
        await self.get_so(user, shipment.sales_order_id)
        return shipment
