"""Lean WMS AI helpers — rule/stats based, no external ML deps."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.ai.schemas import (
    AnomalyItem,
    AnomalyResponse,
    CopilotRequest,
    CopilotResponse,
    ForecastItem,
    ForecastResponse,
    LocationPoint,
    PickPathRequest,
    PickPathResponse,
    SlottingItem,
    SlottingResponse,
)
from app.modules.auth.model import User
from app.modules.catalog.model import Product
from app.modules.inventory.model import MovementType, StockBalance, StockLedger
from app.modules.inventory.service import InventoryService
from app.modules.warehouses.model import Warehouse
from app.security.permissions import enforce_warehouse_scope


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


class AIService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.inv = InventoryService(db)

    async def _scope(self, user: User, warehouse_id: UUID) -> None:
        allowed = await self.inv._user_warehouse_ids(user)
        enforce_warehouse_scope(user.role, allowed, warehouse_id)
        if await self.db.get(Warehouse, warehouse_id) is None:
            raise AppException.not_found("Warehouse not found")

    async def slotting(self, user: User, warehouse_id: UUID, days: int = 30) -> SlottingResponse:
        await self._scope(user, warehouse_id)
        cutoff = datetime.now(UTC) - timedelta(days=days)
        rows = (
            await self.db.execute(
                select(
                    StockLedger.product_id,
                    func.count(StockLedger.id),
                    func.sum(func.abs(StockLedger.qty_change)),
                )
                .where(
                    StockLedger.warehouse_id == warehouse_id,
                    StockLedger.created_at >= cutoff,
                    StockLedger.movement_type.in_(
                        [MovementType.SHIP.value, MovementType.PICK.value, MovementType.RESERVE.value]
                    ),
                )
                .group_by(StockLedger.product_id)
            )
        ).all()

        ranked = sorted(rows, key=lambda r: r[1], reverse=True)
        n = len(ranked) or 1
        items: list[SlottingItem] = []
        a = b = c = 0
        for i, (pid, cnt, qty) in enumerate(ranked):
            product = await self.db.get(Product, pid)
            if product is None:
                continue
            ratio = i / n
            if ratio < 0.2:
                klass, zone = "A", "PICKING"
                a += 1
            elif ratio < 0.5:
                klass, zone = "B", "PICKING"
                b += 1
            else:
                klass, zone = "C", "STORAGE"
                c += 1
            items.append(
                SlottingItem(
                    product_id=pid,
                    sku=product.sku,
                    name=product.name,
                    pick_count=int(cnt),
                    total_qty=qty or Decimal("0"),
                    velocity_class=klass,
                    recommended_zone=zone,
                )
            )
        return SlottingResponse(
            warehouse_id=warehouse_id, days=days, class_a=a, class_b=b, class_c=c, items=items
        )

    async def pick_path(self, user: User, data: PickPathRequest) -> PickPathResponse:
        await self._scope(user, data.warehouse_id)
        start = (data.start_x, data.start_y)
        original = 0.0
        prev = start
        for loc in data.locations:
            original += _dist(prev, (loc.x, loc.y))
            prev = (loc.x, loc.y)

        unvisited = list(data.locations)
        cur = start
        path: list[LocationPoint] = []
        while unvisited:
            nxt = min(unvisited, key=lambda l: _dist(cur, (l.x, l.y)))
            path.append(nxt)
            unvisited.remove(nxt)
            cur = (nxt.x, nxt.y)

        optimized = 0.0
        prev = start
        for loc in path:
            optimized += _dist(prev, (loc.x, loc.y))
            prev = (loc.x, loc.y)

        savings = ((original - optimized) / original * 100) if original > 0 else 0.0
        return PickPathResponse(
            warehouse_id=data.warehouse_id,
            original_distance=round(original, 2),
            optimized_distance=round(optimized, 2),
            savings_pct=round(savings, 2),
            path=path,
        )

    async def anomalies(
        self, user: User, warehouse_id: UUID, days: int = 60, z_threshold: float = 2.5
    ) -> AnomalyResponse:
        await self._scope(user, warehouse_id)
        cutoff = datetime.now(UTC) - timedelta(days=days)
        rows = (
            await self.db.execute(
                select(StockLedger).where(
                    StockLedger.warehouse_id == warehouse_id,
                    StockLedger.created_at >= cutoff,
                )
            )
        ).scalars().all()

        by_product: dict[UUID, list[float]] = defaultdict(list)
        for r in rows:
            by_product[r.product_id].append(float(r.qty_change))

        stats: dict[UUID, tuple[float, float]] = {}
        for pid, vals in by_product.items():
            if len(vals) < 5:
                continue
            mean = sum(vals) / len(vals)
            var = sum((v - mean) ** 2 for v in vals) / len(vals)
            std = math.sqrt(var) or 1e-9
            stats[pid] = (mean, std)

        flagged: list[AnomalyItem] = []
        for r in rows:
            if r.product_id not in stats:
                continue
            mean, std = stats[r.product_id]
            z = abs(float(r.qty_change) - mean) / std
            if z < z_threshold:
                continue
            product = await self.db.get(Product, r.product_id)
            flagged.append(
                AnomalyItem(
                    product_id=r.product_id,
                    sku=product.sku if product else "?",
                    movement_type=r.movement_type,
                    qty_change=r.qty_change,
                    z_score=round(z, 2),
                    risk="HIGH" if z >= 3 else "MEDIUM",
                    reason=f"|qty| outlier z={z:.1f} vs mean {mean:.1f}",
                )
            )
        flagged.sort(key=lambda x: x.z_score, reverse=True)
        return AnomalyResponse(
            warehouse_id=warehouse_id, analyzed=len(rows), anomalies=flagged[:50]
        )

    async def forecast(
        self, user: User, warehouse_id: UUID, horizon_days: int = 14, history_days: int = 60
    ) -> ForecastResponse:
        await self._scope(user, warehouse_id)
        cutoff = datetime.now(UTC) - timedelta(days=history_days)
        rows = (
            await self.db.execute(
                select(
                    StockLedger.product_id,
                    func.sum(func.abs(StockLedger.qty_change)),
                )
                .where(
                    StockLedger.warehouse_id == warehouse_id,
                    StockLedger.created_at >= cutoff,
                    StockLedger.movement_type == MovementType.SHIP.value,
                )
                .group_by(StockLedger.product_id)
            )
        ).all()

        items: list[ForecastItem] = []
        for pid, total in rows:
            product = await self.db.get(Product, pid)
            if product is None:
                continue
            daily = float(total or 0) / max(history_days, 1)
            # simple trend: last half vs first half not computed — mark STABLE
            items.append(
                ForecastItem(
                    product_id=pid,
                    sku=product.sku,
                    name=product.name,
                    daily_avg=round(daily, 4),
                    forecast_daily=round(daily, 4),
                    reorder_point=round(daily * 7 + float(product.reorder_point), 4),
                    trend="STABLE",
                )
            )
        items.sort(key=lambda x: x.forecast_daily, reverse=True)
        return ForecastResponse(
            warehouse_id=warehouse_id, horizon_days=horizon_days, items=items[:100]
        )

    async def copilot(self, user: User, data: CopilotRequest) -> CopilotResponse:
        await self._scope(user, data.warehouse_id)
        q = data.prompt.lower()
        insights: list[str] = []
        actions: list[str] = []
        intent = "GENERAL"

        if any(w in q for w in ("stock", "inventory", "balance", "tồn")):
            intent = "INVENTORY"
            total = await self.db.scalar(
                select(func.count()).select_from(StockBalance).where(
                    StockBalance.warehouse_id == data.warehouse_id
                )
            ) or 0
            insights.append(f"Warehouse has {total} stock balance rows")
            actions.append("GET /api/v1/balances?warehouse_id=...")
        elif any(w in q for w in ("slot", "abc", "velocity", "vị trí")):
            intent = "SLOTTING"
            insights.append("Run ABC slotting on recent pick/ship movements")
            actions.append("GET /api/v1/ai/slotting/{warehouse_id}")
        elif any(w in q for w in ("anomaly", "fraud", "bất thường")):
            intent = "ANOMALY"
            insights.append("Z-score outliers on stock ledger qty changes")
            actions.append("GET /api/v1/ai/anomalies/{warehouse_id}")
        elif any(w in q for w in ("forecast", "demand", "dự báo")):
            intent = "FORECAST"
            insights.append("Ship-history daily average as demand proxy")
            actions.append("GET /api/v1/ai/forecast/{warehouse_id}")
        else:
            insights.append("Supported: inventory, slotting, anomalies, demand forecast")
            actions.extend(
                [
                    "GET /api/v1/ai/slotting/{warehouse_id}",
                    "GET /api/v1/ai/anomalies/{warehouse_id}",
                    "GET /api/v1/ai/forecast/{warehouse_id}",
                ]
            )

        return CopilotResponse(
            warehouse_id=data.warehouse_id,
            query=data.prompt,
            intent=intent,
            summary=f"Intent={intent}. {insights[0] if insights else ''}",
            insights=insights,
            actions=actions,
        )
