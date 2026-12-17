from datetime import datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import Page, PageParams, paginate
from app.modules.reports.schemas import (
    InventoryAgingItem,
    LotTraceItem,
    MaintenanceDowntimeItem,
    WorkOverdueItem,
)


async def get_work_overdue_report(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    work_type: str | None = None,
    assigned_to: int | None = None,
    priority: int | None = None,
) -> Page[WorkOverdueItem]:
    clauses = ["warehouse_id = :wh"]
    bind: dict[str, object] = {"wh": warehouse_id, "limit": params.limit, "offset": params.offset}
    if work_type is not None:
        clauses.append("work_type = :work_type")
        bind["work_type"] = work_type
    if assigned_to is not None:
        clauses.append("assigned_to = :assigned_to")
        bind["assigned_to"] = assigned_to
    if priority is not None:
        clauses.append("priority = :priority")
        bind["priority"] = priority

    where_sql = " AND ".join(clauses)
    total = int(
        (
            await db.execute(text(f"SELECT count(*) FROM v_work_overdue WHERE {where_sql}"), bind)
        ).scalar_one()
    )
    rows = (
        (
            await db.execute(
                text(
                    f"""
                    SELECT work_order_id, warehouse_id, code, work_type, status, priority,
                           assigned_to, due_at, overdue_hours::float8 AS overdue_hours
                    FROM v_work_overdue
                    WHERE {where_sql}
                    ORDER BY priority ASC, due_at ASC
                    LIMIT :limit OFFSET :offset
                    """
                ),
                bind,
            )
        )
        .mappings()
        .all()
    )
    return paginate([WorkOverdueItem(**dict(r)) for r in rows], total, params)


async def get_lot_trace_report(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    lot_id: int | None = None,
    lot_number: str | None = None,
    product_id: int | None = None,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
) -> Page[LotTraceItem]:
    clauses = ["warehouse_id = :wh"]
    bind: dict[str, object] = {"wh": warehouse_id, "limit": params.limit, "offset": params.offset}
    if lot_id is not None:
        clauses.append("lot_id = :lot_id")
        bind["lot_id"] = lot_id
    if lot_number is not None:
        clauses.append("lot_number = :lot_number")
        bind["lot_number"] = lot_number
    if product_id is not None:
        clauses.append("product_id = :product_id")
        bind["product_id"] = product_id
    if from_date is not None:
        clauses.append("created_at >= :from_date")
        bind["from_date"] = from_date
    if to_date is not None:
        clauses.append("created_at <= :to_date")
        bind["to_date"] = to_date

    where_sql = " AND ".join(clauses)
    total = int(
        (
            await db.execute(text(f"SELECT count(*) FROM v_lot_trace WHERE {where_sql}"), bind)
        ).scalar_one()
    )
    rows = (
        (
            await db.execute(
                text(
                    f"""
                    SELECT ledger_id, txn_id, warehouse_id, product_id, sku, product_name,
                           lot_id, lot_number, expiry_date, location_id, location_code,
                           stock_status, qty_change, balance_after, movement_type,
                           source_type, source_id, source_code, reason_code,
                           performed_by, performed_by_name, note, created_at
                    FROM v_lot_trace
                    WHERE {where_sql}
                    ORDER BY ledger_id DESC
                    LIMIT :limit OFFSET :offset
                    """
                ),
                bind,
            )
        )
        .mappings()
        .all()
    )
    return paginate([LotTraceItem(**dict(r)) for r in rows], total, params)


async def get_inventory_aging_report(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    expiring_within_days: int | None = None,
    include_expired: bool = True,
) -> Page[InventoryAgingItem]:
    clauses = ["b.warehouse_id = :wh", "b.on_hand_qty > 0"]
    bind: dict[str, object] = {"wh": warehouse_id, "limit": params.limit, "offset": params.offset}
    if not include_expired:
        clauses.append("(lo.expiry_date IS NULL OR lo.expiry_date >= current_date)")
    if expiring_within_days is not None:
        clauses.append("lo.expiry_date IS NOT NULL AND lo.expiry_date <= current_date + :days")
        bind["days"] = expiring_within_days

    where_sql = " AND ".join(clauses)
    total = int(
        (
            await db.execute(
                text(
                    f"""
                    SELECT count(*)
                    FROM stock_balances b
                    LEFT JOIN lots lo ON lo.id = b.lot_id
                    WHERE {where_sql}
                    """
                ),
                bind,
            )
        ).scalar_one()
    )
    rows = (
        (
            await db.execute(
                text(
                    f"""
                    SELECT b.id AS balance_id, b.location_id, l.code AS location_code,
                           b.product_id, p.sku, p.name AS product_name,
                           b.lot_id, lo.lot_number, lo.expiry_date,
                           CASE WHEN lo.expiry_date IS NOT NULL
                                THEN (lo.expiry_date - current_date)::integer
                                ELSE NULL END AS days_until_expiry,
                           b.status, b.on_hand_qty, b.reserved_qty
                    FROM stock_balances b
                    JOIN locations l ON l.id = b.location_id
                    JOIN products p ON p.id = b.product_id
                    LEFT JOIN lots lo ON lo.id = b.lot_id
                    WHERE {where_sql}
                    ORDER BY lo.expiry_date ASC NULLS LAST, b.id ASC
                    LIMIT :limit OFFSET :offset
                    """
                ),
                bind,
            )
        )
        .mappings()
        .all()
    )
    return paginate([InventoryAgingItem(**dict(r)) for r in rows], total, params)


async def get_maintenance_downtime_report(
    db: AsyncSession,
    warehouse_id: int,
    *,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
) -> list[MaintenanceDowntimeItem]:
    clauses = ["mo.warehouse_id = :wh", "mo.status IN ('COMPLETED','CLOSED')"]
    bind: dict[str, object] = {"wh": warehouse_id}
    if from_date is not None:
        clauses.append("mo.downtime_started_at >= :from_date")
        bind["from_date"] = from_date
    if to_date is not None:
        clauses.append("mo.downtime_ended_at <= :to_date")
        bind["to_date"] = to_date

    where_sql = " AND ".join(clauses)
    rows = (
        (
            await db.execute(
                text(
                    f"""
                    SELECT a.id AS asset_id, a.code AS asset_code, a.name AS asset_name,
                           a.asset_type,
                           count(DISTINCT mo.id)::integer AS order_count,
                           coalesce(
                             sum(
                               CASE WHEN mo.downtime_started_at IS NOT NULL
                                     AND mo.downtime_ended_at IS NOT NULL
                                    THEN EXTRACT(EPOCH FROM (
                                        mo.downtime_ended_at - mo.downtime_started_at
                                    )) / 3600.0
                                    ELSE 0 END
                             ), 0
                           )::float8 AS total_downtime_hours,
                           coalesce(sum(parts.parts_cost), 0) AS total_parts_cost
                    FROM assets a
                    JOIN maintenance_orders mo ON mo.asset_id = a.id
                    LEFT JOIN LATERAL (
                        SELECT coalesce(sum(mp.qty * mp.unit_cost), 0) AS parts_cost
                        FROM maintenance_order_parts mp
                        WHERE mp.maintenance_order_id = mo.id
                    ) parts ON true
                    WHERE {where_sql}
                    GROUP BY a.id, a.code, a.name, a.asset_type
                    ORDER BY total_downtime_hours DESC, a.code ASC
                    """
                ),
                bind,
            )
        )
        .mappings()
        .all()
    )
    return [
        MaintenanceDowntimeItem(
            asset_id=r["asset_id"],
            asset_code=r["asset_code"],
            asset_name=r["asset_name"],
            asset_type=r["asset_type"],
            order_count=r["order_count"],
            total_downtime_hours=r["total_downtime_hours"],
            total_parts_cost=Decimal(r["total_parts_cost"]),
        )
        for r in rows
    ]
