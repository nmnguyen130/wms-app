import math
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import Page, PageParams, paginate
from app.modules.ai.schemas import (
    DemandForecastItem,
    ReplenishmentRecommendRequest,
    ReplenishmentRuleRecommendation,
    SeverityLevel,
)
from app.modules.ai.services.guardrails import get_cached_json, set_cached_json
from app.modules.catalog.models import Product
from app.modules.inbound.models import PurchaseOrder, PurchaseOrderLine
from app.modules.inventory.models import ReplenishmentRule, StockBalance, StockLedger
from app.modules.locations.models import Location

_Z_TABLE = {
    0.80: 0.842,
    0.85: 1.036,
    0.90: 1.282,
    0.95: 1.645,
    0.98: 2.054,
    0.99: 2.326,
}


def _z_score(service_level: float) -> float:
    nearest = min(_Z_TABLE.keys(), key=lambda k: abs(k - service_level))
    return _Z_TABLE[nearest]


def _holt_damped(series: list[float], horizon: int) -> tuple[float, float, str]:
    """Simple Holt damped-trend smoothing; falls back to SMA for short/flat series."""
    if not series:
        return 0.0, 0.0, "ZERO_HISTORY"
    if len(series) < 14:
        avg = sum(series) / len(series)
        return avg, 0.0, "MOVING_AVERAGE"

    alpha, beta, phi = 0.3, 0.1, 0.85
    level = series[0]
    trend = (series[min(6, len(series) - 1)] - series[0]) / max(1, min(6, len(series) - 1))
    for y in series[1:]:
        prev_level = level
        level = alpha * y + (1 - alpha) * (level + phi * trend)
        trend = beta * (level - prev_level) + (1 - beta) * phi * trend

    # Average daily forecast over horizon
    total = 0.0
    phi_pow = phi
    for _ in range(horizon):
        total += max(0.0, level + phi_pow * trend)
        phi_pow *= phi
    avg_daily = total / horizon
    trend_pct = round(
        ((avg_daily - (sum(series) / len(series))) / max(1e-6, sum(series) / len(series))) * 100, 1
    )
    return avg_daily, trend_pct, "HOLT_WINTERS_DAMPED"


async def get_demand_forecasts(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    horizon_days: int = 30,
    lookback_days: int = 90,
    product_id: int | None = None,
    category_id: int | None = None,
    only_at_risk: bool = False,
    service_level: float = 0.95,
    force_refresh: bool = False,
) -> Page[DemandForecastItem]:
    cache_key = (
        f"wms:ai:forecast:{warehouse_id}:{horizon_days}:{lookback_days}:"
        f"{product_id}:{category_id}:{only_at_risk}:{service_level}:{params.page}:{params.limit}"
    )
    if not force_refresh and (cached := await get_cached_json(cache_key)) is not None:
        return Page[DemandForecastItem].model_validate(cached)

    now = datetime.now(UTC)
    since = now - timedelta(days=lookback_days)
    today = now.date()

    prod_stmt = select(Product).where(Product.is_active.is_(True))
    if product_id is not None:
        prod_stmt = prod_stmt.where(Product.id == product_id)
    if category_id is not None:
        prod_stmt = prod_stmt.where(Product.category_id == category_id)
    products = list((await db.execute(prod_stmt.order_by(Product.id.asc()))).scalars().all())
    if not products:
        return paginate([], 0, params)

    prod_ids = [p.id for p in products]

    # Available stock per product
    bal_rows = (
        await db.execute(
            select(
                StockBalance.product_id,
                func.coalesce(func.sum(StockBalance.on_hand_qty - StockBalance.reserved_qty), 0),
            )
            .where(
                StockBalance.warehouse_id == warehouse_id,
                StockBalance.product_id.in_(prod_ids),
                StockBalance.status == "AVAILABLE",
            )
            .group_by(StockBalance.product_id)
        )
    ).all()
    avail_map = {r[0]: Decimal(r[1]) for r in bal_rows}

    # Open PO inbound qty per product
    po_rows = (
        await db.execute(
            select(
                PurchaseOrderLine.product_id,
                func.coalesce(
                    func.sum(
                        func.greatest(
                            PurchaseOrderLine.ordered_qty - PurchaseOrderLine.received_qty, 0
                        )
                    ),
                    0,
                ),
            )
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
            .where(
                PurchaseOrder.warehouse_id == warehouse_id,
                PurchaseOrder.status.in_(("ISSUED", "PARTIALLY_RECEIVED")),
                PurchaseOrderLine.product_id.in_(prod_ids),
            )
            .group_by(PurchaseOrderLine.product_id)
        )
    ).all()
    inbound_map = {r[0]: Decimal(r[1]) for r in po_rows}

    # Daily outbound consumption from stock_ledger (SHIPMENT preferred; fallback PICK)
    day_col = func.date_trunc("day", StockLedger.created_at).label("day")
    ledger_rows = (
        await db.execute(
            select(
                StockLedger.product_id,
                day_col,
                func.sum(func.abs(StockLedger.qty_change)).label("qty"),
            )
            .where(
                StockLedger.warehouse_id == warehouse_id,
                StockLedger.product_id.in_(prod_ids),
                StockLedger.movement_type == "SHIPMENT",
                StockLedger.qty_change < 0,
                StockLedger.created_at >= since,
            )
            .group_by(StockLedger.product_id, day_col)
        )
    ).all()

    daily_series: dict[int, dict[date, float]] = defaultdict(dict)
    for pid, dt, qty in ledger_rows:
        daily_series[pid][dt.date()] = float(qty or 0)

    z = _z_score(service_level)
    lead_time_days = 7.0
    items: list[DemandForecastItem] = []

    for p in products:
        day_map = daily_series.get(p.id, {})
        series = [
            day_map.get(today - timedelta(days=i), 0.0) for i in range(lookback_days - 1, -1, -1)
        ]
        nonzero_days = sum(1 for v in series if v > 0)

        avg_daily, trend_pct, method = _holt_damped(
            series if nonzero_days > 0 else [], horizon_days
        )
        mean_raw = sum(series) / len(series) if series else 0.0
        variance = (
            sum((x - mean_raw) ** 2 for x in series) / max(1, len(series) - 1) if series else 0.0
        )
        stddev = math.sqrt(variance)

        safety_stock = z * stddev * math.sqrt(lead_time_days)
        forecast_total = avg_daily * horizon_days
        available = max(Decimal("0"), avail_map.get(p.id, Decimal("0")))
        inbound = max(Decimal("0"), inbound_map.get(p.id, Decimal("0")))

        dos: float | None = None
        stockout_date: date | None = None
        if avg_daily > 0:
            dos = round(float(available) / avg_daily, 1)
            stockout_date = today + timedelta(days=int(dos))

        net_available = float(available + inbound)
        reorder_qty = max(0.0, forecast_total + safety_stock - net_available)

        if dos is not None and dos <= 3:
            risk: SeverityLevel = "CRITICAL"
        elif dos is not None and dos <= 7:
            risk = "HIGH"
        elif reorder_qty > 0:
            risk = "MEDIUM"
        else:
            risk = "LOW"

        if only_at_risk and risk == "LOW":
            continue

        confidence = round(min(0.95, 0.35 + 0.6 * min(1.0, nonzero_days / 21.0)), 2)
        items.append(
            DemandForecastItem(
                product_id=p.id,
                sku=p.sku,
                product_name=p.name,
                available_qty=available.quantize(Decimal("0.0001")),
                inbound_open_po_qty=inbound.quantize(Decimal("0.0001")),
                avg_daily_demand=Decimal(str(round(avg_daily, 4))),
                demand_stddev=Decimal(str(round(stddev, 4))),
                trend_pct=trend_pct,
                forecast_qty=Decimal(str(round(forecast_total, 4))),
                safety_stock_qty=Decimal(str(round(safety_stock, 4))),
                days_of_supply=dos,
                projected_stockout_date=stockout_date,
                suggested_reorder_qty=Decimal(str(round(reorder_qty, 4))),
                risk_level=risk,
                confidence_score=confidence,
                method=method,
            )
        )

    risk_order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
    items.sort(key=lambda x: (risk_order[x.risk_level], x.days_of_supply or 99999.0, x.product_id))
    total = len(items)
    page_items = items[params.offset : params.offset + params.limit]
    result = paginate(page_items, total, params)
    await set_cached_json(cache_key, result.model_dump(mode="json"))
    return result


async def get_replenishment_recommendations(
    db: AsyncSession,
    warehouse_id: int,
    body: ReplenishmentRecommendRequest,
) -> list[ReplenishmentRuleRecommendation]:
    since = datetime.now(UTC) - timedelta(days=body.lookback_days)

    pick_stmt = (
        select(
            StockLedger.location_id,
            StockLedger.product_id,
            func.sum(func.abs(StockLedger.qty_change)).label("picked_qty"),
        )
        .where(
            StockLedger.warehouse_id == warehouse_id,
            StockLedger.movement_type == "PICK",
            StockLedger.qty_change < 0,
            StockLedger.created_at >= since,
        )
        .group_by(StockLedger.location_id, StockLedger.product_id)
    )
    if body.location_ids:
        pick_stmt = pick_stmt.where(StockLedger.location_id.in_(body.location_ids))
    pick_rows = (await db.execute(pick_stmt)).all()
    if not pick_rows:
        return []

    loc_ids = {r[0] for r in pick_rows}
    prod_ids = {r[1] for r in pick_rows}

    locs = {
        loc.id: loc
        for loc in (await db.execute(select(Location).where(Location.id.in_(loc_ids)))).scalars()
    }
    prods = {
        p.id: p
        for p in (await db.execute(select(Product).where(Product.id.in_(prod_ids)))).scalars()
    }
    existing_rules = {
        (r.location_id, r.product_id): r
        for r in (
            await db.execute(
                select(ReplenishmentRule).where(
                    ReplenishmentRule.warehouse_id == warehouse_id,
                    ReplenishmentRule.location_id.in_(loc_ids),
                )
            )
        ).scalars()
    }

    recs: list[ReplenishmentRuleRecommendation] = []
    for loc_id, prod_id, total_picked in pick_rows:
        loc = locs.get(loc_id)
        prod = prods.get(prod_id)
        if not loc or not prod or not loc.is_pickable:
            continue
        avg_daily = Decimal(total_picked) / Decimal(body.lookback_days)
        if avg_daily <= 0:
            continue
        rec_min = (avg_daily * Decimal(body.min_cover_days)).quantize(Decimal("0.0001"))
        rec_target = max(
            rec_min + Decimal("1.0000"),
            (avg_daily * Decimal(body.target_cover_days)).quantize(Decimal("0.0001")),
        )
        rule = existing_rules.get((loc_id, prod_id))
        reason = (
            "New rule suggested from pick velocity"
            if rule is None
            else f"Adjust cover to {body.min_cover_days}d min / {body.target_cover_days}d target"
        )
        recs.append(
            ReplenishmentRuleRecommendation(
                location_id=loc_id,
                location_code=loc.code,
                product_id=prod_id,
                sku=prod.sku,
                current_min_qty=rule.min_qty if rule else None,
                current_target_qty=rule.target_qty if rule else None,
                recommended_min_qty=rec_min,
                recommended_target_qty=rec_target,
                avg_daily_pick_qty=avg_daily.quantize(Decimal("0.0001")),
                reason=reason,
            )
        )
    recs.sort(key=lambda r: r.avg_daily_pick_qty, reverse=True)
    return recs
