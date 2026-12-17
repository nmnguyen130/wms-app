import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai.schemas import AIInsightRead, AnomalyScanRequest, AnomalyScanResponse
from app.modules.ai.services.insights import upsert_insight
from app.modules.catalog.models import Product
from app.modules.inbound.models import PurchaseOrder, Receipt, ReceiptLine
from app.modules.inventory.models import StockLedger
from app.modules.maintenance.models import Asset, MaintenanceOrder
from app.modules.partners.models import Partner
from app.modules.work.models import OperationException


async def scan_anomalies(
    db: AsyncSession,
    warehouse_id: int,
    _actor_id: int,
    body: AnomalyScanRequest,
) -> AnomalyScanResponse:
    since = datetime.now(UTC) - timedelta(days=body.lookback_days)
    created_count = 0
    updated_count = 0
    out_insights: list[AIInsightRead] = []

    if "INVENTORY" in body.domains:
        rows = (
            await db.execute(
                select(
                    StockLedger.product_id,
                    func.sum(func.abs(StockLedger.qty_change)).label("loss_qty"),
                    func.count(StockLedger.id).label("adj_count"),
                )
                .where(
                    StockLedger.warehouse_id == warehouse_id,
                    StockLedger.movement_type == "ADJUSTMENT",
                    StockLedger.reason_code.in_(("LOSS", "DAMAGE", "COUNT_VARIANCE")),
                    StockLedger.created_at >= since,
                )
                .group_by(StockLedger.product_id)
            )
        ).all()
        if len(rows) >= 2:
            vals = [float(r.loss_qty or 0) for r in rows]
            mean = sum(vals) / len(vals)
            std = math.sqrt(sum((v - mean) ** 2 for v in vals) / max(1, len(vals) - 1))
            for r in rows:
                z = (float(r.loss_qty or 0) - mean) / std if std > 0 else 0.0
                if z >= body.z_threshold or (
                    std == 0 and float(r.loss_qty or 0) > 0 and r.adj_count >= 3
                ):
                    prod = await db.get(Product, r.product_id)
                    sku = prod.sku if prod else str(r.product_id)
                    insight, created = await upsert_insight(
                        db,
                        warehouse_id=warehouse_id,
                        insight_type="SHRINKAGE_ANOMALY",
                        severity="HIGH" if z >= 3.0 else "MEDIUM",
                        title=f"Shrinkage anomaly detected for {sku}",
                        summary=(
                            f"Product {sku} recorded {r.loss_qty} units of loss/variance "
                            f"across {r.adj_count} adjustments in "
                            f"{body.lookback_days}d (z={z:.2f})."
                        ),
                        confidence_score=Decimal(str(round(min(0.95, 0.60 + z * 0.08), 4))),
                        entity_type="PRODUCT",
                        entity_id=r.product_id,
                        dedupe_key=f"SHRINKAGE:PRODUCT:{r.product_id}",
                        payload={
                            "product_id": r.product_id,
                            "loss_qty": str(r.loss_qty),
                            "adjustment_count": int(r.adj_count),
                            "z_score": round(z, 2),
                        },
                    )
                    created_count += int(created)
                    updated_count += int(not created)
                    out_insights.append(AIInsightRead.model_validate(insight))

    if "PICKING" in body.domains:
        rows = (
            await db.execute(
                select(
                    OperationException.location_id,
                    OperationException.product_id,
                    func.count(OperationException.id).label("cnt"),
                )
                .where(
                    OperationException.warehouse_id == warehouse_id,
                    OperationException.exception_type.in_(("SHORT_PICK", "LOCATION_EMPTY")),
                    OperationException.reported_at >= since,
                    OperationException.location_id.is_not(None),
                )
                .group_by(OperationException.location_id, OperationException.product_id)
                .having(func.count(OperationException.id) >= 2)
            )
        ).all()
        for r in rows:
            insight, created = await upsert_insight(
                db,
                warehouse_id=warehouse_id,
                insight_type="PICK_EXCEPTION_HOTSPOT",
                severity="HIGH" if r.cnt >= 4 else "MEDIUM",
                title=f"Pick exception hotspot at location {r.location_id}",
                summary=(
                    f"{r.cnt} SHORT_PICK/LOCATION_EMPTY exceptions at location {r.location_id} "
                    f"in the last {body.lookback_days} days. Recommend SPOT cycle count."
                ),
                confidence_score=Decimal("0.8600"),
                entity_type="LOCATION",
                entity_id=r.location_id,
                dedupe_key=f"PICK_HOTSPOT:LOC:{r.location_id}:PROD:{r.product_id}",
                payload={
                    "location_id": r.location_id,
                    "product_id": r.product_id,
                    "exception_count": int(r.cnt),
                },
            )
            created_count += int(created)
            updated_count += int(not created)
            out_insights.append(AIInsightRead.model_validate(insight))

    if "SUPPLIER_QC" in body.domains:
        rows = (
            await db.execute(
                select(
                    PurchaseOrder.supplier_id,
                    func.sum(ReceiptLine.received_qty).label("rcvd"),
                    func.sum(ReceiptLine.rejected_qty).label("rejd"),
                )
                .join(Receipt, Receipt.id == ReceiptLine.receipt_id)
                .join(PurchaseOrder, PurchaseOrder.id == Receipt.purchase_order_id)
                .where(
                    Receipt.warehouse_id == warehouse_id,
                    Receipt.created_at >= since,
                )
                .group_by(PurchaseOrder.supplier_id)
                .having(func.sum(ReceiptLine.received_qty) > 0)
            )
        ).all()
        for r in rows:
            rate = float(r.rejd or 0) / float(r.rcvd)
            if rate >= 0.08:
                partner = await db.get(Partner, r.supplier_id)
                name = partner.name if partner else f"Supplier {r.supplier_id}"
                insight, created = await upsert_insight(
                    db,
                    warehouse_id=warehouse_id,
                    insight_type="SUPPLIER_QC_RISK",
                    severity="CRITICAL" if rate >= 0.20 else "HIGH",
                    title=f"Elevated QC rejection rate for {name}",
                    summary=(
                        f"{name} had {rate * 100:.1f}% rejected qty ({r.rejd}/{r.rcvd}) "
                        f"over the last {body.lookback_days} days."
                    ),
                    confidence_score=Decimal("0.8800"),
                    entity_type="PARTNER",
                    entity_id=r.supplier_id,
                    dedupe_key=f"SUPPLIER_QC:{r.supplier_id}",
                    payload={
                        "supplier_id": r.supplier_id,
                        "received_qty": str(r.rcvd),
                        "rejected_qty": str(r.rejd),
                        "rejection_rate": round(rate, 4),
                    },
                )
                created_count += int(created)
                updated_count += int(not created)
                out_insights.append(AIInsightRead.model_validate(insight))

    if "MAINTENANCE" in body.domains:
        rows = (
            await db.execute(
                select(
                    MaintenanceOrder.asset_id,
                    func.count(MaintenanceOrder.id).label("cnt"),
                    func.sum(
                        case(
                            (
                                MaintenanceOrder.downtime_ended_at.is_not(None),
                                func.extract(
                                    "epoch",
                                    MaintenanceOrder.downtime_ended_at
                                    - MaintenanceOrder.downtime_started_at,
                                )
                                / 3600.0,
                            ),
                            else_=0.0,
                        )
                    ).label("downtime_hrs"),
                )
                .where(
                    MaintenanceOrder.warehouse_id == warehouse_id,
                    MaintenanceOrder.order_type == "CORRECTIVE",
                    MaintenanceOrder.requested_at >= since,
                )
                .group_by(MaintenanceOrder.asset_id)
                .having(func.count(MaintenanceOrder.id) >= 2)
            )
        ).all()
        for r in rows:
            asset = await db.get(Asset, r.asset_id)
            code = asset.code if asset else str(r.asset_id)
            insight, created = await upsert_insight(
                db,
                warehouse_id=warehouse_id,
                insight_type="PREDICTIVE_MAINTENANCE",
                severity="HIGH" if r.cnt >= 3 else "MEDIUM",
                title=f"Recurring breakdowns on asset {code}",
                summary=(
                    f"Asset {code} had {r.cnt} corrective maintenance orders "
                    f"({float(r.downtime_hrs or 0):.1f}h downtime) in {body.lookback_days}d."
                ),
                confidence_score=Decimal("0.8200"),
                entity_type="ASSET",
                entity_id=r.asset_id,
                dedupe_key=f"MAINT_RISK:ASSET:{r.asset_id}",
                payload={
                    "asset_id": r.asset_id,
                    "corrective_count": int(r.cnt),
                    "downtime_hours": round(float(r.downtime_hrs or 0), 2),
                },
            )
            created_count += int(created)
            updated_count += int(not created)
            out_insights.append(AIInsightRead.model_validate(insight))

    return AnomalyScanResponse(
        scanned_domains=body.domains,
        created_count=created_count,
        updated_count=updated_count,
        insights=out_insights,
    )
