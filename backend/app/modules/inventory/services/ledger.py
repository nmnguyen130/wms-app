from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import case, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.catalog.models import Lot, Product
from app.modules.inventory.models import (
    InventoryAdjustment,
    InventoryAdjustmentLine,
    StockBalance,
    StockLedger,
)
from app.modules.inventory.schemas import (
    IntegrityCheckResult,
    StatusChangeRequest,
    StockBalanceRead,
    StockBalanceSummaryRead,
    StockLedgerRead,
)
from app.modules.locations.service import get_location
from app.modules.warehouses.service import next_doc_code


@dataclass(frozen=True, slots=True)
class LedgerEntryInput:
    balance_id: int
    warehouse_id: int
    location_id: int
    product_id: int
    lot_id: int | None
    stock_status: str
    qty_change: Decimal
    movement_type: str
    source_type: str
    source_id: int
    performed_by: int
    source_code: str | None = None
    reason_code: str | None = None
    note: str | None = None


async def ensure_balance(
    db: AsyncSession,
    warehouse_id: int,
    location_id: int,
    product_id: int,
    lot_id: int | None,
    status: str = "AVAILABLE",
) -> StockBalance:
    """Idempotently create or fetch a stock_balances row (always starts at on_hand_qty=0)."""
    stmt = (
        pg_insert(StockBalance)
        .values(
            warehouse_id=warehouse_id,
            location_id=location_id,
            product_id=product_id,
            lot_id=lot_id,
            status=status,
        )
        .on_conflict_do_nothing(constraint="uq_stock_balance")
    )
    await db.execute(stmt)
    row = (
        await db.execute(
            select(StockBalance).where(
                StockBalance.warehouse_id == warehouse_id,
                StockBalance.location_id == location_id,
                StockBalance.product_id == product_id,
                StockBalance.lot_id.is_not_distinct_from(lot_id),
                StockBalance.status == status,
            )
        )
    ).scalar_one()
    return row


async def post_ledger_entries(
    db: AsyncSession,
    entries: list[LedgerEntryInput],
    *,
    txn_id: UUID | None = None,
) -> list[StockLedger]:
    """Insert stock_ledger rows in ascending balance_id order sharing one txn_id."""
    if not entries:
        return []
    tx = txn_id or uuid4()
    ordered = sorted(entries, key=lambda e: e.balance_id)
    created: list[StockLedger] = []
    for item in ordered:
        row = StockLedger(
            txn_id=tx,
            warehouse_id=item.warehouse_id,
            balance_id=item.balance_id,
            location_id=item.location_id,
            product_id=item.product_id,
            lot_id=item.lot_id,
            stock_status=item.stock_status,
            qty_change=item.qty_change,
            balance_after=Decimal("0"),  # overwritten by BEFORE INSERT trigger
            movement_type=item.movement_type,
            source_type=item.source_type,
            source_id=item.source_id,
            source_code=item.source_code,
            reason_code=item.reason_code,
            performed_by=item.performed_by,
            note=item.note,
        )
        db.add(row)
        created.append(row)
    await db.flush()
    return created


async def reserve_balance(db: AsyncSession, balance_id: int, qty: Decimal) -> None:
    if qty <= 0:
        raise BadRequestError("Reservation qty must be positive")
    res = (
        await db.execute(
            update(StockBalance)
            .where(
                StockBalance.id == balance_id,
                StockBalance.status == "AVAILABLE",
                StockBalance.on_hand_qty - StockBalance.reserved_qty >= qty,
            )
            .values(
                reserved_qty=StockBalance.reserved_qty + qty,
                version=StockBalance.version + 1,
            )
            .returning(StockBalance.id)
        )
    ).scalar_one_or_none()
    if res is None:
        raise ConflictError(f"Insufficient available stock on balance {balance_id}")


async def release_reservation(db: AsyncSession, balance_id: int, qty: Decimal) -> None:
    if qty <= 0:
        return
    res = (
        await db.execute(
            update(StockBalance)
            .where(
                StockBalance.id == balance_id,
                StockBalance.reserved_qty >= qty,
            )
            .values(
                reserved_qty=StockBalance.reserved_qty - qty,
                version=StockBalance.version + 1,
            )
            .returning(StockBalance.id)
        )
    ).scalar_one_or_none()
    if res is None:
        raise ConflictError(f"Cannot release {qty} reservation from balance {balance_id}")


def _to_balance_read(b: StockBalance) -> StockBalanceRead:
    return StockBalanceRead(
        id=b.id,
        warehouse_id=b.warehouse_id,
        location_id=b.location_id,
        product_id=b.product_id,
        lot_id=b.lot_id,
        status=b.status,
        on_hand_qty=b.on_hand_qty,
        reserved_qty=b.reserved_qty,
        available_qty=b.on_hand_qty - b.reserved_qty,
        version=b.version,
        updated_at=b.updated_at,
    )


async def list_balances(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    product_id: int | None = None,
    location_id: int | None = None,
    lot_id: int | None = None,
    status: str | None = None,
    only_available: bool = False,
    expiring_before: date | None = None,
) -> Page[StockBalanceRead]:
    stmt = select(StockBalance).where(
        StockBalance.warehouse_id == warehouse_id,
        StockBalance.on_hand_qty > 0,
    )
    if product_id is not None:
        stmt = stmt.where(StockBalance.product_id == product_id)
    if location_id is not None:
        stmt = stmt.where(StockBalance.location_id == location_id)
    if lot_id is not None:
        stmt = stmt.where(StockBalance.lot_id == lot_id)
    if status is not None:
        stmt = stmt.where(StockBalance.status == status)
    if only_available:
        stmt = stmt.where(
            StockBalance.status == "AVAILABLE",
            StockBalance.on_hand_qty > StockBalance.reserved_qty,
        )
    if expiring_before is not None:
        stmt = stmt.join(Lot, Lot.id == StockBalance.lot_id).where(
            Lot.expiry_date.is_not(None), Lot.expiry_date <= expiring_before
        )

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(StockBalance.id.asc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([_to_balance_read(r) for r in rows], total, params)


async def get_balance_summary(
    db: AsyncSession, warehouse_id: int, params: PageParams, *, product_id: int | None = None
) -> Page[StockBalanceSummaryRead]:
    stmt = (
        select(
            StockBalance.product_id,
            func.coalesce(func.sum(StockBalance.on_hand_qty), 0).label("total_on_hand"),
            func.coalesce(func.sum(StockBalance.reserved_qty), 0).label("total_reserved"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            StockBalance.status == "AVAILABLE",
                            StockBalance.on_hand_qty - StockBalance.reserved_qty,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("available_qty"),
            func.coalesce(
                func.sum(
                    case((StockBalance.status == "QC_HOLD", StockBalance.on_hand_qty), else_=0)
                ),
                0,
            ).label("qc_hold_qty"),
            func.coalesce(
                func.sum(
                    case((StockBalance.status == "QUARANTINE", StockBalance.on_hand_qty), else_=0)
                ),
                0,
            ).label("quarantine_qty"),
            func.coalesce(
                func.sum(
                    case((StockBalance.status == "DAMAGED", StockBalance.on_hand_qty), else_=0)
                ),
                0,
            ).label("damaged_qty"),
        )
        .where(StockBalance.warehouse_id == warehouse_id, StockBalance.on_hand_qty > 0)
        .group_by(StockBalance.product_id)
    )
    if product_id is not None:
        stmt = stmt.where(StockBalance.product_id == product_id)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        await db.execute(
            stmt.order_by(StockBalance.product_id.asc()).offset(params.offset).limit(params.limit)
        )
    ).all()
    items = [
        StockBalanceSummaryRead(
            product_id=r.product_id,
            total_on_hand=r.total_on_hand,
            total_reserved=r.total_reserved,
            available_qty=r.available_qty,
            qc_hold_qty=r.qc_hold_qty,
            quarantine_qty=r.quarantine_qty,
            damaged_qty=r.damaged_qty,
        )
        for r in rows
    ]
    return paginate(items, total, params)


async def list_ledger(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    product_id: int | None = None,
    location_id: int | None = None,
    lot_id: int | None = None,
    movement_type: str | None = None,
    source_type: str | None = None,
    source_id: int | None = None,
    txn_id: UUID | None = None,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
) -> Page[StockLedgerRead]:
    stmt = select(StockLedger).where(StockLedger.warehouse_id == warehouse_id)
    if product_id is not None:
        stmt = stmt.where(StockLedger.product_id == product_id)
    if location_id is not None:
        stmt = stmt.where(StockLedger.location_id == location_id)
    if lot_id is not None:
        stmt = stmt.where(StockLedger.lot_id == lot_id)
    if movement_type is not None:
        stmt = stmt.where(StockLedger.movement_type == movement_type)
    if source_type is not None:
        stmt = stmt.where(StockLedger.source_type == source_type)
    if source_id is not None:
        stmt = stmt.where(StockLedger.source_id == source_id)
    if txn_id is not None:
        stmt = stmt.where(StockLedger.txn_id == txn_id)
    if from_date is not None:
        stmt = stmt.where(StockLedger.created_at >= from_date)
    if to_date is not None:
        stmt = stmt.where(StockLedger.created_at <= to_date)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(StockLedger.id.desc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([StockLedgerRead.model_validate(r) for r in rows], total, params)


async def change_stock_status(
    db: AsyncSession,
    warehouse_id: int,
    data: StatusChangeRequest,
    actor_id: int,
) -> list[StockLedgerRead]:
    await get_location(db, warehouse_id, data.location_id)
    if await db.get(Product, data.product_id) is None:
        raise NotFoundError(f"Product {data.product_id} not found")

    src_bal = await ensure_balance(
        db, warehouse_id, data.location_id, data.product_id, data.lot_id, data.from_status
    )
    dst_bal = await ensure_balance(
        db, warehouse_id, data.location_id, data.product_id, data.lot_id, data.to_status
    )

    locked = (
        (
            await db.execute(
                select(StockBalance)
                .where(StockBalance.id.in_([src_bal.id, dst_bal.id]))
                .order_by(StockBalance.id.asc())
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    by_id = {b.id: b for b in locked}
    src = by_id[src_bal.id]
    if src.on_hand_qty - src.reserved_qty < data.qty:
        raise ConflictError("Insufficient unreserved stock for status change")

    code = await next_doc_code(db, warehouse_id, "ADJ")
    now = datetime.now(UTC)
    adj = InventoryAdjustment(
        warehouse_id=warehouse_id,
        code=code,
        status="POSTED",
        reason_code="STATUS_CHANGE",
        approval_required=False,
        note=data.note,
        created_by=actor_id,
        submitted_at=now,
        posted_at=now,
    )
    db.add(adj)
    await db.flush()

    db.add(
        InventoryAdjustmentLine(
            warehouse_id=warehouse_id,
            adjustment_id=adj.id,
            line_no=1,
            location_id=data.location_id,
            product_id=data.product_id,
            lot_id=data.lot_id,
            stock_status=data.from_status,
            qty_delta=-data.qty,
            note=data.note,
        )
    )
    db.add(
        InventoryAdjustmentLine(
            warehouse_id=warehouse_id,
            adjustment_id=adj.id,
            line_no=2,
            location_id=data.location_id,
            product_id=data.product_id,
            lot_id=data.lot_id,
            stock_status=data.to_status,
            qty_delta=data.qty,
            note=data.note,
        )
    )
    await db.flush()

    entries = [
        LedgerEntryInput(
            balance_id=src_bal.id,
            warehouse_id=warehouse_id,
            location_id=data.location_id,
            product_id=data.product_id,
            lot_id=data.lot_id,
            stock_status=data.from_status,
            qty_change=-data.qty,
            movement_type="ADJUSTMENT",
            source_type="ADJUSTMENT",
            source_id=adj.id,
            source_code=adj.code,
            reason_code="STATUS_CHANGE",
            performed_by=actor_id,
            note=data.note,
        ),
        LedgerEntryInput(
            balance_id=dst_bal.id,
            warehouse_id=warehouse_id,
            location_id=data.location_id,
            product_id=data.product_id,
            lot_id=data.lot_id,
            stock_status=data.to_status,
            qty_change=data.qty,
            movement_type="ADJUSTMENT",
            source_type="ADJUSTMENT",
            source_id=adj.id,
            source_code=adj.code,
            reason_code="STATUS_CHANGE",
            performed_by=actor_id,
            note=data.note,
        ),
    ]
    ledgers = await post_ledger_entries(db, entries)
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="inventory_adjustment",
        entity_id=adj.id,
        action="STATUS_CHANGE",
        warehouse_id=warehouse_id,
        to_status="POSTED",
        details={
            "from_status": data.from_status,
            "to_status": data.to_status,
            "qty": str(data.qty),
        },
    )
    return [StockLedgerRead.model_validate(r) for r in ledgers]


async def run_integrity_checks(db: AsyncSession, warehouse_id: int) -> IntegrityCheckResult:
    """Run Section 5.6 integrity checks (a)-(d) for a warehouse; all must return 0 rows."""
    q_a = text(
        """
        SELECT b.id FROM stock_balances b
        LEFT JOIN (SELECT balance_id, sum(qty_change) AS s FROM stock_ledger GROUP BY balance_id) l
          ON l.balance_id = b.id
        WHERE b.warehouse_id = :wh AND b.on_hand_qty <> coalesce(l.s, 0)
        """
    )
    q_b = text(
        """
        SELECT b.id FROM stock_balances b
        LEFT JOIN work_tasks t ON t.source_balance_id = b.id AND t.status IN ('PENDING','SKIPPED')
        WHERE b.warehouse_id = :wh
        GROUP BY b.id, b.reserved_qty
        HAVING b.reserved_qty <> coalesce(sum(t.expected_qty), 0)
        """
    )
    q_c = text(
        """
        SELECT txn_id FROM stock_ledger
        WHERE warehouse_id = :wh
          AND movement_type IN ('QC_ACCEPT','QC_REJECT','PUTAWAY','PICK','MOVE','REPLENISH')
        GROUP BY txn_id
        HAVING sum(qty_change) <> 0
        """
    )
    q_d = text(
        """
        SELECT l.id FROM sales_order_lines l
        LEFT JOIN (
          SELECT sales_order_line_id, sum(expected_qty) AS res
          FROM work_tasks WHERE status IN ('PENDING','SKIPPED') GROUP BY 1
        ) t ON t.sales_order_line_id = l.id
        LEFT JOIN (
          SELECT pi.sales_order_line_id, sum(pi.qty) AS shp
          FROM package_items pi
          JOIN packages p ON p.id = pi.package_id
          JOIN shipments s ON s.id = p.shipment_id
            AND s.status IN ('SHIPPED','DELIVERED','FAILED','RETURNED')
          GROUP BY 1
        ) p ON p.sales_order_line_id = l.id
        WHERE l.warehouse_id = :wh
          AND (l.reserved_qty <> coalesce(t.res, 0) OR l.shipped_qty <> coalesce(p.shp, 0))
        """
    )

    mismatches_a = list((await db.execute(q_a, {"wh": warehouse_id})).scalars().all())
    mismatches_b = list((await db.execute(q_b, {"wh": warehouse_id})).scalars().all())
    mismatches_c = list((await db.execute(q_c, {"wh": warehouse_id})).scalars().all())
    mismatches_d = list((await db.execute(q_d, {"wh": warehouse_id})).scalars().all())

    healthy = not (mismatches_a or mismatches_b or mismatches_c or mismatches_d)
    return IntegrityCheckResult(
        balance_vs_ledger_mismatches=mismatches_a,
        reservation_vs_tasks_mismatches=mismatches_b,
        unbalanced_move_txns=mismatches_c,
        so_line_counter_mismatches=mismatches_d,
        is_healthy=healthy,
    )
