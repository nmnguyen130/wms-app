from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.modules.ai.schemas import (
    PutawayRecommendationItem,
    PutawayRecommendRequest,
    PutawayRecommendResponse,
    SlottingAnalyzeRequest,
    SlottingAnalyzeResponse,
    SlottingProposal,
)
from app.modules.ai.services.insights import upsert_insight
from app.modules.catalog.models import Product
from app.modules.inventory.models import CycleCountLine, StockBalance, StockLedger
from app.modules.locations.models import Location

_DISALLOWED_PUTAWAY_TYPES = frozenset({"RECEIVING", "STAGING", "QC_HOLD", "QUARANTINE", "RETURNS"})


async def _compute_abc_classes(
    db: AsyncSession, warehouse_id: int, lookback_days: int = 60
) -> dict[int, Literal["A", "B", "C"]]:
    since = datetime.now(UTC) - timedelta(days=lookback_days)
    rows = (
        await db.execute(
            select(
                StockLedger.product_id,
                func.sum(func.abs(StockLedger.qty_change)).label("vol"),
            )
            .where(
                StockLedger.warehouse_id == warehouse_id,
                StockLedger.movement_type == "PICK",
                StockLedger.qty_change < 0,
                StockLedger.created_at >= since,
            )
            .group_by(StockLedger.product_id)
            .order_by(func.sum(func.abs(StockLedger.qty_change)).desc())
        )
    ).all()
    total_vol = sum(float(r[1] or 0) for r in rows)
    if total_vol <= 0:
        return {}
    abc: dict[int, Literal["A", "B", "C"]] = {}
    cum = 0.0
    for pid, vol in rows:
        cum += float(vol or 0) / total_vol
        if cum <= 0.80:
            abc[pid] = "A"
        elif cum <= 0.95:
            abc[pid] = "B"
        else:
            abc[pid] = "C"
    return abc


async def recommend_putaway_bins(
    db: AsyncSession,
    warehouse_id: int,
    body: PutawayRecommendRequest,
) -> PutawayRecommendResponse:
    product = await db.get(Product, body.product_id)
    if product is None or not product.is_active:
        raise NotFoundError(f"Active product {body.product_id} not found")

    abc_map = await _compute_abc_classes(db, warehouse_id)
    abc_class: Literal["A", "B", "C"] = abc_map.get(body.product_id, "C")

    locked_locs = set(
        (
            await db.execute(
                select(CycleCountLine.location_id).where(
                    CycleCountLine.warehouse_id == warehouse_id,
                    CycleCountLine.status != "ACCEPTED",
                )
            )
        ).scalars()
    )

    locs = list(
        (
            await db.execute(
                select(Location).where(
                    Location.warehouse_id == warehouse_id,
                    Location.is_active.is_(True),
                    Location.can_store_inventory.is_(True),
                    Location.location_type.notin_(_DISALLOWED_PUTAWAY_TYPES),
                )
            )
        )
        .scalars()
        .all()
    )

    bal_rows = (
        await db.execute(
            select(
                StockBalance.location_id,
                StockBalance.product_id,
                StockBalance.lot_id,
                StockBalance.on_hand_qty,
            ).where(
                StockBalance.warehouse_id == warehouse_id,
                StockBalance.on_hand_qty > 0,
            )
        )
    ).all()

    loc_total: dict[int, Decimal] = defaultdict(Decimal)
    loc_products: dict[int, set[int]] = defaultdict(set)
    loc_lots: dict[int, set[tuple[int, int | None]]] = defaultdict(set)
    for lid, pid, lot_id, qty in bal_rows:
        loc_total[lid] += Decimal(qty)
        loc_products[lid].add(pid)
        loc_lots[lid].add((pid, lot_id))

    scored: list[PutawayRecommendationItem] = []
    for loc in locs:
        if loc.id in locked_locs or loc.id == body.source_location_id:
            continue
        used = loc_total.get(loc.id, Decimal("0"))
        avail_cap: Decimal | None = None
        if loc.max_capacity is not None:
            avail_cap = loc.max_capacity - used
            if avail_cap < body.qty:
                continue

        score = 0.40
        reasons: list[str] = []

        same_sku = body.product_id in loc_products.get(loc.id, set())
        same_lot = (body.product_id, body.lot_id) in loc_lots.get(loc.id, set())
        if same_lot:
            score += 0.25
            reasons.append("Consolidates same SKU and lot")
        elif same_sku:
            score += 0.10
            reasons.append("Consolidates same SKU")
        elif not loc_products.get(loc.id):
            score += 0.15
            reasons.append("Empty bin avoids SKU/lot mixing")

        seq = loc.pick_sequence
        if abc_class == "A" and loc.location_type == "PICKING":
            score += 0.20
            reasons.append("A-class fast mover matched to PICKING zone")
        elif abc_class == "C" and loc.location_type == "STORAGE":
            score += 0.15
            reasons.append("C-class slow mover placed in reserve STORAGE")

        if seq is not None:
            if abc_class == "A" and seq <= 50:
                score += 0.10
                reasons.append(f"Low pick_sequence ({seq}) reduces travel")
            elif abc_class == "C" and seq >= 50:
                score += 0.05

        scored.append(
            PutawayRecommendationItem(
                location_id=loc.id,
                location_code=loc.code,
                location_type=loc.location_type,
                pick_sequence=loc.pick_sequence,
                score=round(min(0.99, score), 4),
                available_capacity=avail_cap,
                same_sku_present=same_sku,
                reasons=reasons or ["Eligible storage capacity available"],
            )
        )

    scored.sort(key=lambda r: (-r.score, r.pick_sequence or 999999, r.location_id))
    return PutawayRecommendResponse(
        product_id=body.product_id,
        abc_class=abc_class,
        recommendations=scored[: body.top_k],
    )


async def analyze_slotting(
    db: AsyncSession,
    warehouse_id: int,
    actor_id: int,
    body: SlottingAnalyzeRequest,
) -> SlottingAnalyzeResponse:
    abc_map = await _compute_abc_classes(db, warehouse_id, body.lookback_days)
    summary = {"A": 0, "B": 0, "C": 0}
    for cls in abc_map.values():
        summary[cls] += 1

    # Find A-class SKUs in high pick_sequence (> 50) or STORAGE when prime PICKING bins exist
    pick_locs = list(
        (
            await db.execute(
                select(Location)
                .where(
                    Location.warehouse_id == warehouse_id,
                    Location.is_active.is_(True),
                    Location.is_pickable.is_(True),
                )
                .order_by(Location.pick_sequence.asc().nulls_last(), Location.id.asc())
            )
        )
        .scalars()
        .all()
    )
    if not pick_locs:
        return SlottingAnalyzeResponse(abc_summary=summary, misplaced_count=0, proposals=[])

    bal_rows = (
        await db.execute(
            select(StockBalance, Location, Product)
            .join(Location, Location.id == StockBalance.location_id)
            .join(Product, Product.id == StockBalance.product_id)
            .where(
                StockBalance.warehouse_id == warehouse_id,
                StockBalance.status == "AVAILABLE",
                StockBalance.on_hand_qty > StockBalance.reserved_qty,
                Location.is_active.is_(True),
            )
        )
    ).all()

    occupied_locs = {b.location_id for b, _, _ in bal_rows}
    prime_empty_bins = [
        loc for loc in pick_locs if loc.id not in occupied_locs and (loc.pick_sequence or 999) <= 30
    ]

    proposals: list[SlottingProposal] = []
    for bal, loc, prod in bal_rows:
        abc = abc_map.get(prod.id, "C")
        if abc != "A":
            continue
        cur_seq = loc.pick_sequence if loc.pick_sequence is not None else 999
        if loc.location_type == "PICKING" and cur_seq <= 30:
            continue
        if not prime_empty_bins:
            break
        target = prime_empty_bins.pop(0)
        tgt_seq = target.pick_sequence if target.pick_sequence is not None else 10
        saving = round(max(10.0, min(75.0, ((cur_seq - tgt_seq) / max(1, cur_seq)) * 100.0)), 1)
        qty_move = (bal.on_hand_qty - bal.reserved_qty).quantize(Decimal("0.0001"))

        insight_id: int | None = None
        if body.persist_insights:
            insight, _ = await upsert_insight(
                db,
                warehouse_id=warehouse_id,
                insight_type="SLOTTING_OPTIMIZATION",
                severity="MEDIUM",
                title=f"Move fast-mover {prod.sku} to prime bin {target.code}",
                summary=(
                    f"A-class SKU {prod.sku} is in {loc.code} (seq={cur_seq}); "
                    f"moving to {target.code} (seq={tgt_seq}) saves ~{saving}% pick travel."
                ),
                confidence_score=Decimal("0.8400"),
                entity_type="PRODUCT",
                entity_id=prod.id,
                dedupe_key=f"SLOTTING:{prod.id}:{loc.id}:{target.id}",
                payload={
                    "product_id": prod.id,
                    "source_balance_id": bal.id,
                    "from_location_id": loc.id,
                    "to_location_id": target.id,
                    "qty": str(qty_move),
                },
            )
            insight_id = insight.id

        proposals.append(
            SlottingProposal(
                product_id=prod.id,
                sku=prod.sku,
                abc_class="A",
                xyz_class="X",
                from_location_id=loc.id,
                from_location_code=loc.code,
                from_pick_sequence=loc.pick_sequence,
                to_location_id=target.id,
                to_location_code=target.code,
                to_pick_sequence=target.pick_sequence,
                qty_to_move=qty_move,
                estimated_pick_distance_saving_pct=saving,
                insight_id=insight_id,
            )
        )
        if len(proposals) >= body.max_proposals:
            break

    return SlottingAnalyzeResponse(
        abc_summary=summary,
        misplaced_count=len(proposals),
        proposals=proposals,
    )
