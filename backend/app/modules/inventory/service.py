from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.pagination import PageParams
from app.modules.audit.service import record_audit
from app.modules.auth.model import User
from app.modules.catalog.model import Product
from app.modules.inventory.model import (
    CYCLE_COUNT_TRANSITIONS,
    CycleCount,
    CycleCountItem,
    CycleCountStatus,
    Lot,
    MovementType,
    StockBalance,
    StockLedger,
    StockStatus,
)
from app.modules.inventory.schemas import (
    CycleCountCreate,
    CycleCountSubmit,
    LotCreate,
    StockAdjustmentRequest,
    StockTransferRequest,
)
from app.modules.warehouses.model import Location
from app.security.permissions import enforce_warehouse_scope, is_super_admin, Role


class InventoryService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def _user_warehouse_ids(self, user: User) -> list[UUID] | None:
        if is_super_admin(user.role) or user.role == Role.ADMIN.value:
            return None
        from sqlalchemy import text

        rows = (
            await self.db.execute(
                text("SELECT warehouse_id FROM user_warehouses WHERE user_id = :uid"),
                {"uid": user.id},
            )
        ).all()
        return [r[0] for r in rows]

    async def _enforce_location(self, user: User, location_id: UUID) -> Location:
        loc = await self.db.get(Location, location_id)
        if loc is None:
            raise AppException.not_found("Location not found")
        allowed = await self._user_warehouse_ids(user)
        enforce_warehouse_scope(user.role, allowed, loc.warehouse_id)
        return loc

    # --- Lot ---
    async def create_lot(self, user: User, data: LotCreate) -> Lot:
        product = await self.db.get(Product, data.product_id)
        if product is None:
            raise AppException.not_found("Product not found")
        lot_number = data.lot_number.strip().upper()
        existing = await self.db.scalar(
            select(Lot).where(Lot.product_id == data.product_id, Lot.lot_number == lot_number)
        )
        if existing:
            raise AppException.conflict(f"Lot '{lot_number}' already exists for this product")

        lot = Lot(
            product_id=data.product_id,
            supplier_id=data.supplier_id,
            lot_number=lot_number,
            manufactured_date=data.manufactured_date,
            expiry_date=data.expiry_date,
            qc_status=data.qc_status.value,
        )
        self.db.add(lot)
        await self.db.flush()
        record_audit(
            self.db, actor_id=user.id, action="LOT_CREATED",
            entity_type="Lot", entity_id=lot.id, details=f"lot={lot_number}",
        )
        return lot

    async def get_lot(self, lot_id: UUID) -> Lot:
        lot = await self.db.get(Lot, lot_id)
        if lot is None:
            raise AppException.not_found("Lot not found")
        return lot

    async def list_lots(
        self, params: PageParams, product_id: UUID | None = None
    ) -> tuple[list[Lot], int]:
        stmt = select(Lot)
        count_stmt = select(func.count()).select_from(Lot)
        if product_id:
            stmt = stmt.where(Lot.product_id == product_id)
            count_stmt = count_stmt.where(Lot.product_id == product_id)
        total = await self.db.scalar(count_stmt) or 0
        items = list(
            (
                await self.db.scalars(
                    stmt.order_by(Lot.created_at.desc()).offset(params.offset).limit(params.limit)
                )
            ).all()
        )
        return items, total

    # --- Balance helpers ---
    async def _get_balance(
        self,
        *,
        location_id: UUID,
        product_id: UUID,
        lot_id: UUID | None,
        status: str,
        lock: bool = False,
    ) -> StockBalance | None:
        stmt = select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.product_id == product_id,
            StockBalance.status == status,
        )
        if lot_id is None:
            stmt = stmt.where(StockBalance.lot_id.is_(None))
        else:
            stmt = stmt.where(StockBalance.lot_id == lot_id)
        if lock:
            stmt = stmt.with_for_update()
        return await self.db.scalar(stmt)

    async def _get_or_create_balance(
        self,
        *,
        warehouse_id: UUID,
        location_id: UUID,
        product_id: UUID,
        lot_id: UUID | None,
        status: str,
    ) -> StockBalance:
        bal = await self._get_balance(
            location_id=location_id, product_id=product_id, lot_id=lot_id, status=status, lock=True
        )
        if bal is None:
            bal = StockBalance(
                warehouse_id=warehouse_id,
                location_id=location_id,
                product_id=product_id,
                lot_id=lot_id,
                status=status,
            )
            self.db.add(bal)
            await self.db.flush()
        return bal

    async def _apply_change(
        self,
        *,
        user: User,
        balance: StockBalance,
        qty_change: Decimal,
        movement_type: str,
        reference_type: str,
        reference_code: str,
        note: str | None = None,
        allow_negative: bool = False,
    ) -> StockLedger:
        new_on_hand = balance.on_hand_qty + qty_change
        if not allow_negative and new_on_hand < 0:
            raise AppException.conflict("Insufficient on-hand quantity")
        if balance.reserved_qty > new_on_hand:
            raise AppException.conflict("Reserved quantity exceeds on-hand after change")

        balance.on_hand_qty = new_on_hand
        ledger = StockLedger(
            warehouse_id=balance.warehouse_id,
            location_id=balance.location_id,
            product_id=balance.product_id,
            lot_id=balance.lot_id,
            movement_type=movement_type,
            reference_type=reference_type,
            reference_code=reference_code,
            qty_change=qty_change,
            balance_after=new_on_hand,
            performed_by=user.id,
            note=note,
        )
        self.db.add(ledger)
        await self.db.flush()
        return ledger

    async def transfer(self, user: User, data: StockTransferRequest) -> list[StockLedger]:
        from_loc = await self._enforce_location(user, data.from_location_id)
        to_loc = await self._enforce_location(user, data.to_location_id)
        if from_loc.warehouse_id != to_loc.warehouse_id:
            raise AppException.bad_request("Cross-warehouse transfer requires STO (not in lean core)")
        if data.from_location_id == data.to_location_id:
            raise AppException.bad_request("from and to location must differ")

        ref = f"TRF-{uuid4().hex[:10].upper()}"
        src = await self._get_or_create_balance(
            warehouse_id=from_loc.warehouse_id,
            location_id=from_loc.id,
            product_id=data.product_id,
            lot_id=data.lot_id,
            status=StockStatus.AVAILABLE.value,
        )
        out_ledger = await self._apply_change(
            user=user,
            balance=src,
            qty_change=-data.qty,
            movement_type=MovementType.TRANSFER.value,
            reference_type="TRANSFER",
            reference_code=ref,
            note=data.note,
        )
        dst = await self._get_or_create_balance(
            warehouse_id=to_loc.warehouse_id,
            location_id=to_loc.id,
            product_id=data.product_id,
            lot_id=data.lot_id,
            status=StockStatus.AVAILABLE.value,
        )
        in_ledger = await self._apply_change(
            user=user,
            balance=dst,
            qty_change=data.qty,
            movement_type=MovementType.TRANSFER.value,
            reference_type="TRANSFER",
            reference_code=ref,
            note=data.note,
        )
        return [out_ledger, in_ledger]

    async def adjust(self, user: User, data: StockAdjustmentRequest) -> StockLedger:
        loc = await self._enforce_location(user, data.location_id)
        bal = await self._get_or_create_balance(
            warehouse_id=loc.warehouse_id,
            location_id=loc.id,
            product_id=data.product_id,
            lot_id=data.lot_id,
            status=data.status.value,
        )
        ref = f"ADJ-{uuid4().hex[:10].upper()}"
        return await self._apply_change(
            user=user,
            balance=bal,
            qty_change=data.qty_change,
            movement_type=MovementType.ADJUSTMENT.value,
            reference_type="ADJUSTMENT",
            reference_code=ref,
            note=data.note,
            allow_negative=False,
        )


    async def post_movement(
        self,
        user: User,
        *,
        location_id: UUID,
        product_id: UUID,
        lot_id: UUID | None,
        qty_change: Decimal,
        movement_type: str,
        reference_type: str,
        reference_code: str,
        reference_id: UUID | None = None,
        status: str = StockStatus.AVAILABLE.value,
        note: str | None = None,
        allow_negative: bool = False,
    ) -> StockLedger:
        """Generic stock posting used by inbound/outbound modules."""
        loc = await self._enforce_location(user, location_id)
        bal = await self._get_or_create_balance(
            warehouse_id=loc.warehouse_id,
            location_id=loc.id,
            product_id=product_id,
            lot_id=lot_id,
            status=status,
        )
        ledger = await self._apply_change(
            user=user,
            balance=bal,
            qty_change=qty_change,
            movement_type=movement_type,
            reference_type=reference_type,
            reference_code=reference_code,
            note=note,
            allow_negative=allow_negative,
        )
        if reference_id is not None:
            ledger.reference_id = reference_id
            await self.db.flush()
        return ledger

    async def reserve(
        self,
        user: User,
        *,
        balance: StockBalance,
        qty: Decimal,
        reference_type: str,
        reference_code: str,
        reference_id: UUID | None = None,
        note: str | None = None,
    ) -> StockLedger:
        if qty <= 0:
            raise AppException.bad_request("Reserve qty must be positive")
        if balance.available_qty < qty:
            raise AppException.conflict("Insufficient available quantity to reserve")
        balance.reserved_qty += qty
        ledger = StockLedger(
            warehouse_id=balance.warehouse_id,
            location_id=balance.location_id,
            product_id=balance.product_id,
            lot_id=balance.lot_id,
            movement_type=MovementType.RESERVE.value,
            reference_type=reference_type,
            reference_code=reference_code,
            reference_id=reference_id,
            qty_change=Decimal("0"),
            balance_after=balance.on_hand_qty,
            performed_by=user.id,
            note=note or f"reserve +{qty}",
        )
        self.db.add(ledger)
        await self.db.flush()
        return ledger

    async def release_reserve(
        self,
        user: User,
        *,
        balance: StockBalance,
        qty: Decimal,
        reference_type: str,
        reference_code: str,
        reference_id: UUID | None = None,
    ) -> None:
        if qty <= 0:
            return
        if balance.reserved_qty < qty:
            raise AppException.conflict("Cannot release more than reserved")
        balance.reserved_qty -= qty
        self.db.add(
            StockLedger(
                warehouse_id=balance.warehouse_id,
                location_id=balance.location_id,
                product_id=balance.product_id,
                lot_id=balance.lot_id,
                movement_type=MovementType.RELEASE.value,
                reference_type=reference_type,
                reference_code=reference_code,
                reference_id=reference_id,
                qty_change=Decimal("0"),
                balance_after=balance.on_hand_qty,
                performed_by=user.id,
                note=f"release -{qty}",
            )
        )
        await self.db.flush()

    async def consume_reserved(
        self,
        user: User,
        *,
        balance: StockBalance,
        qty: Decimal,
        movement_type: str,
        reference_type: str,
        reference_code: str,
        reference_id: UUID | None = None,
        note: str | None = None,
    ) -> StockLedger:
        """Ship/pick: decrease on_hand and reserved together."""
        if qty <= 0:
            raise AppException.bad_request("qty must be positive")
        if balance.reserved_qty < qty or balance.on_hand_qty < qty:
            raise AppException.conflict("Insufficient reserved/on-hand quantity")
        balance.reserved_qty -= qty
        balance.on_hand_qty -= qty
        ledger = StockLedger(
            warehouse_id=balance.warehouse_id,
            location_id=balance.location_id,
            product_id=balance.product_id,
            lot_id=balance.lot_id,
            movement_type=movement_type,
            reference_type=reference_type,
            reference_code=reference_code,
            reference_id=reference_id,
            qty_change=-qty,
            balance_after=balance.on_hand_qty,
            performed_by=user.id,
            note=note,
        )
        self.db.add(ledger)
        await self.db.flush()
        return ledger

    async def find_available_balances(
        self,
        *,
        warehouse_id: UUID,
        product_id: UUID,
        qty_needed: Decimal,
    ) -> list[tuple[StockBalance, Decimal]]:
        """FIFO by updated_at for allocation. Returns (balance, take_qty) list."""
        stmt = (
            select(StockBalance)
            .where(
                StockBalance.warehouse_id == warehouse_id,
                StockBalance.product_id == product_id,
                StockBalance.status == StockStatus.AVAILABLE.value,
                StockBalance.on_hand_qty > StockBalance.reserved_qty,
            )
            .order_by(StockBalance.updated_at.asc())
            .with_for_update()
        )
        balances = list((await self.db.scalars(stmt)).all())
        remaining = qty_needed
        picks: list[tuple[StockBalance, Decimal]] = []
        for bal in balances:
            if remaining <= 0:
                break
            avail = bal.available_qty
            if avail <= 0:
                continue
            take = min(avail, remaining)
            picks.append((bal, take))
            remaining -= take
        if remaining > 0:
            raise AppException.conflict("Insufficient available stock to allocate")
        return picks

    async def list_balances(
        self,
        user: User,
        params: PageParams,
        warehouse_id: UUID | None = None,
        product_id: UUID | None = None,
        location_id: UUID | None = None,
    ) -> tuple[list[StockBalance], int]:
        allowed = await self._user_warehouse_ids(user)
        stmt = select(StockBalance)
        count_stmt = select(func.count()).select_from(StockBalance)
        if allowed is not None:
            if not allowed:
                return [], 0
            stmt = stmt.where(StockBalance.warehouse_id.in_(allowed))
            count_stmt = count_stmt.where(StockBalance.warehouse_id.in_(allowed))
        if warehouse_id:
            enforce_warehouse_scope(user.role, allowed, warehouse_id)
            stmt = stmt.where(StockBalance.warehouse_id == warehouse_id)
            count_stmt = count_stmt.where(StockBalance.warehouse_id == warehouse_id)
        if product_id:
            stmt = stmt.where(StockBalance.product_id == product_id)
            count_stmt = count_stmt.where(StockBalance.product_id == product_id)
        if location_id:
            stmt = stmt.where(StockBalance.location_id == location_id)
            count_stmt = count_stmt.where(StockBalance.location_id == location_id)

        total = await self.db.scalar(count_stmt) or 0
        items = list(
            (
                await self.db.scalars(
                    stmt.order_by(StockBalance.updated_at.desc())
                    .offset(params.offset)
                    .limit(params.limit)
                )
            ).all()
        )
        return items, total

    async def list_ledger(
        self,
        user: User,
        params: PageParams,
        warehouse_id: UUID | None = None,
        product_id: UUID | None = None,
    ) -> tuple[list[StockLedger], int]:
        allowed = await self._user_warehouse_ids(user)
        stmt = select(StockLedger)
        count_stmt = select(func.count()).select_from(StockLedger)
        if allowed is not None:
            if not allowed:
                return [], 0
            stmt = stmt.where(StockLedger.warehouse_id.in_(allowed))
            count_stmt = count_stmt.where(StockLedger.warehouse_id.in_(allowed))
        if warehouse_id:
            enforce_warehouse_scope(user.role, allowed, warehouse_id)
            stmt = stmt.where(StockLedger.warehouse_id == warehouse_id)
            count_stmt = count_stmt.where(StockLedger.warehouse_id == warehouse_id)
        if product_id:
            stmt = stmt.where(StockLedger.product_id == product_id)
            count_stmt = count_stmt.where(StockLedger.product_id == product_id)

        total = await self.db.scalar(count_stmt) or 0
        items = list(
            (
                await self.db.scalars(
                    stmt.order_by(StockLedger.created_at.desc())
                    .offset(params.offset)
                    .limit(params.limit)
                )
            ).all()
        )
        return items, total

    # --- Cycle count ---
    async def create_cycle_count(self, user: User, data: CycleCountCreate) -> CycleCount:
        allowed = await self._user_warehouse_ids(user)
        enforce_warehouse_scope(user.role, allowed, data.warehouse_id)

        bal_stmt = select(StockBalance).where(StockBalance.warehouse_id == data.warehouse_id)
        if data.location_id:
            bal_stmt = bal_stmt.where(StockBalance.location_id == data.location_id)
        balances = list((await self.db.scalars(bal_stmt)).all())
        if not balances:
            raise AppException.bad_request("No stock balances to count in scope")

        code = f"CC-{datetime.now(UTC).strftime('%Y%m%d')}-{uuid4().hex[:6].upper()}"
        cc = CycleCount(
            count_code=code,
            warehouse_id=data.warehouse_id,
            location_id=data.location_id,
            created_by=user.id,
            note=data.note,
        )
        self.db.add(cc)
        await self.db.flush()
        for bal in balances:
            self.db.add(
                CycleCountItem(
                    cycle_count_id=cc.id,
                    stock_balance_id=bal.id,
                    system_qty=bal.on_hand_qty,
                )
            )
        await self.db.flush()
        await self.db.refresh(cc)
        return cc

    async def get_cycle_count(self, user: User, count_id: UUID) -> CycleCount:
        cc = await self.db.get(CycleCount, count_id)
        if cc is None:
            raise AppException.not_found("Cycle count not found")
        allowed = await self._user_warehouse_ids(user)
        enforce_warehouse_scope(user.role, allowed, cc.warehouse_id)
        return cc

    async def submit_cycle_count(
        self, user: User, count_id: UUID, data: CycleCountSubmit
    ) -> CycleCount:
        cc = await self.get_cycle_count(user, count_id)
        allowed = CYCLE_COUNT_TRANSITIONS.get(cc.status, set())
        if CycleCountStatus.COUNTED.value not in allowed:
            raise AppException.conflict(f"Cannot submit cycle count in status {cc.status}")

        by_id = {item.stock_balance_id: item for item in cc.items}
        for line in data.items:
            item = by_id.get(line.stock_balance_id)
            if item is None:
                raise AppException.bad_request(
                    f"stock_balance_id {line.stock_balance_id} not in this count"
                )
            item.counted_qty = line.counted_qty
            item.variance_qty = line.counted_qty - item.system_qty

        cc.status = CycleCountStatus.COUNTED.value
        cc.counted_by = user.id
        await self.db.flush()
        return cc

    async def approve_cycle_count(self, user: User, count_id: UUID) -> CycleCount:
        cc = await self.get_cycle_count(user, count_id)
        allowed = CYCLE_COUNT_TRANSITIONS.get(cc.status, set())
        if CycleCountStatus.APPROVED.value not in allowed:
            raise AppException.conflict(f"Cannot approve cycle count in status {cc.status}")

        ref = cc.count_code
        for item in cc.items:
            if item.counted_qty is None or item.variance_qty == 0:
                continue
            bal = await self.db.get(StockBalance, item.stock_balance_id, with_for_update=True)
            if bal is None:
                continue
            await self._apply_change(
                user=user,
                balance=bal,
                qty_change=item.variance_qty,
                movement_type=MovementType.CYCLE_COUNT.value,
                reference_type="CYCLE_COUNT",
                reference_code=ref,
                note="Cycle count approval",
            )
            bal.last_counted_at = datetime.now(UTC)

        cc.status = CycleCountStatus.APPROVED.value
        cc.approved_by = user.id
        await self.db.flush()
        return cc
