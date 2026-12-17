from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ForbiddenError
from app.core.pagination import PageParams
from app.modules.ai.providers.base import ToolSpec
from app.modules.ai.services.forecasting import get_demand_forecasts
from app.modules.catalog.models import Lot, Product
from app.modules.inbound.models import PurchaseOrder
from app.modules.inventory.models import StockBalance, StockLedger
from app.modules.locations.models import Location
from app.modules.maintenance.models import Asset
from app.modules.outbound.models import SalesOrder
from app.modules.work.models import OperationException, WorkOrder
from app.security.rbac import Permission, Principal, has_warehouse_permission

ToolHandler = Callable[[AsyncSession, int, Principal, dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True, slots=True)
class RegisteredTool:
    spec: ToolSpec
    required_permissions: tuple[Permission, ...]
    handler: ToolHandler


async def _tool_stock_summary(
    db: AsyncSession, warehouse_id: int, _principal: Principal, args: dict[str, Any]
) -> dict[str, Any]:
    stmt = (
        select(
            Product.sku,
            Product.name,
            Location.code.label("location_code"),
            StockBalance.status,
            func.sum(StockBalance.on_hand_qty).label("on_hand"),
            func.sum(StockBalance.reserved_qty).label("reserved"),
        )
        .join(Product, Product.id == StockBalance.product_id)
        .join(Location, Location.id == StockBalance.location_id)
        .where(StockBalance.warehouse_id == warehouse_id, StockBalance.on_hand_qty > 0)
        .group_by(Product.sku, Product.name, Location.code, StockBalance.status)
        .limit(20)
    )
    if sku := args.get("sku"):
        stmt = stmt.where(Product.sku == str(sku))
    if loc := args.get("location_code"):
        stmt = stmt.where(Location.code == str(loc))
    if st := args.get("status"):
        stmt = stmt.where(StockBalance.status == str(st))
    rows = (await db.execute(stmt)).all()
    return {
        "rows": [
            {
                "sku": r.sku,
                "product_name": r.name,
                "location_code": r.location_code,
                "status": r.status,
                "on_hand_qty": str(r.on_hand),
                "reserved_qty": str(r.reserved),
            }
            for r in rows
        ]
    }


async def _tool_expiring_lots(
    db: AsyncSession, warehouse_id: int, _principal: Principal, args: dict[str, Any]
) -> dict[str, Any]:
    within_days = max(1, min(365, int(args.get("within_days") or 30)))
    cutoff = date.today() + timedelta(days=within_days)
    stmt = (
        select(
            Product.sku,
            Lot.lot_number,
            Lot.expiry_date,
            func.sum(StockBalance.on_hand_qty).label("qty"),
        )
        .join(Lot, Lot.id == StockBalance.lot_id)
        .join(Product, Product.id == StockBalance.product_id)
        .where(
            StockBalance.warehouse_id == warehouse_id,
            StockBalance.on_hand_qty > 0,
            Lot.expiry_date.is_not(None),
            Lot.expiry_date <= cutoff,
        )
        .group_by(Product.sku, Lot.lot_number, Lot.expiry_date)
        .order_by(Lot.expiry_date.asc())
        .limit(20)
    )
    if sku := args.get("product_sku"):
        stmt = stmt.where(Product.sku == str(sku))
    rows = (await db.execute(stmt)).all()
    return {
        "within_days": within_days,
        "lots": [
            {
                "sku": r.sku,
                "lot_number": r.lot_number,
                "expiry_date": r.expiry_date.isoformat() if r.expiry_date else None,
                "qty": str(r.qty),
            }
            for r in rows
        ],
    }


async def _tool_order_status(
    db: AsyncSession, warehouse_id: int, principal: Principal, args: dict[str, Any]
) -> dict[str, Any]:
    doc_type = str(args.get("doc_type") or "SO").upper()
    code = str(args.get("code") or "").strip()
    if doc_type == "PO":
        if not has_warehouse_permission(principal, warehouse_id, Permission.INBOUND_READ):
            raise ForbiddenError("Insufficient permissions for purchase orders")
        po = (
            await db.execute(
                select(PurchaseOrder).where(
                    PurchaseOrder.warehouse_id == warehouse_id, PurchaseOrder.code == code
                )
            )
        ).scalar_one_or_none()
        if po is None:
            return {"found": False, "doc_type": "PO", "code": code}
        return {
            "found": True,
            "doc_type": "PO",
            "id": po.id,
            "code": po.code,
            "status": po.status,
            "expected_date": po.expected_date.isoformat() if po.expected_date else None,
        }

    if not has_warehouse_permission(principal, warehouse_id, Permission.OUTBOUND_READ):
        raise ForbiddenError("Insufficient permissions for sales orders")
    so = (
        await db.execute(
            select(SalesOrder).where(
                SalesOrder.warehouse_id == warehouse_id, SalesOrder.code == code
            )
        )
    ).scalar_one_or_none()
    if so is None:
        return {"found": False, "doc_type": "SO", "code": code}
    return {
        "found": True,
        "doc_type": "SO",
        "id": so.id,
        "code": so.code,
        "status": so.status,
        "priority": so.priority,
        "requested_ship_date": so.requested_ship_date.isoformat()
        if so.requested_ship_date
        else None,
    }


async def _tool_work_queue_summary(
    db: AsyncSession, warehouse_id: int, _principal: Principal, args: dict[str, Any]
) -> dict[str, Any]:
    stmt = select(
        WorkOrder.work_type,
        WorkOrder.status,
        func.count(WorkOrder.id).label("cnt"),
    ).where(
        WorkOrder.warehouse_id == warehouse_id,
        WorkOrder.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS", "PENDING_REVIEW")),
    )
    if wt := args.get("work_type"):
        stmt = stmt.where(WorkOrder.work_type == str(wt))
    if args.get("overdue_only"):
        stmt = stmt.where(WorkOrder.due_at.is_not(None), WorkOrder.due_at < datetime.now())
    rows = (await db.execute(stmt.group_by(WorkOrder.work_type, WorkOrder.status))).all()
    return {
        "summary": [
            {"work_type": r.work_type, "status": r.status, "count": int(r.cnt)} for r in rows
        ]
    }


async def _tool_open_exceptions(
    db: AsyncSession, warehouse_id: int, _principal: Principal, args: dict[str, Any]
) -> dict[str, Any]:
    limit = max(1, min(20, int(args.get("limit") or 10)))
    stmt = (
        select(OperationException)
        .where(
            OperationException.warehouse_id == warehouse_id,
            OperationException.status == "OPEN",
        )
        .order_by(OperationException.reported_at.desc())
        .limit(limit)
    )
    if et := args.get("exception_type"):
        stmt = stmt.where(OperationException.exception_type == str(et))
    rows = (await db.execute(stmt)).scalars().all()
    return {
        "exceptions": [
            {
                "id": e.id,
                "code": e.code,
                "exception_type": e.exception_type,
                "description": e.description,
                "reported_at": e.reported_at.isoformat(),
            }
            for e in rows
        ]
    }


async def _tool_lot_trace(
    db: AsyncSession, warehouse_id: int, _principal: Principal, args: dict[str, Any]
) -> dict[str, Any]:
    lot_number = str(args.get("lot_number") or "").strip()
    rows = (
        await db.execute(
            select(
                StockLedger.movement_type,
                StockLedger.qty_change,
                StockLedger.source_code,
                StockLedger.created_at,
                Location.code.label("location_code"),
            )
            .join(Lot, Lot.id == StockLedger.lot_id)
            .join(Location, Location.id == StockLedger.location_id)
            .where(StockLedger.warehouse_id == warehouse_id, Lot.lot_number == lot_number)
            .order_by(StockLedger.id.desc())
            .limit(20)
        )
    ).all()
    return {
        "lot_number": lot_number,
        "movements": [
            {
                "movement_type": r.movement_type,
                "qty_change": str(r.qty_change),
                "location_code": r.location_code,
                "source_code": r.source_code,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
    }


async def _tool_asset_maintenance_status(
    db: AsyncSession, warehouse_id: int, _principal: Principal, args: dict[str, Any]
) -> dict[str, Any]:
    stmt = select(Asset).where(Asset.warehouse_id == warehouse_id).limit(20)
    if code := args.get("asset_code"):
        stmt = stmt.where(Asset.code == str(code))
    assets = (await db.execute(stmt)).scalars().all()
    return {
        "assets": [
            {
                "id": a.id,
                "code": a.code,
                "name": a.name,
                "asset_type": a.asset_type,
                "status": a.status,
            }
            for a in assets
        ]
    }


async def _tool_demand_forecast(
    db: AsyncSession, warehouse_id: int, _principal: Principal, args: dict[str, Any]
) -> dict[str, Any]:
    sku = str(args.get("sku") or "").strip()
    horizon = max(7, min(90, int(args.get("horizon_days") or 30)))
    prod = (await db.execute(select(Product).where(Product.sku == sku))).scalar_one_or_none()
    if prod is None:
        return {"found": False, "sku": sku}
    page = await get_demand_forecasts(
        db,
        warehouse_id,
        PageParams(page=1, limit=5),
        horizon_days=horizon,
        product_id=prod.id,
    )
    return {"found": True, "forecasts": [item.model_dump(mode="json") for item in page.items]}


COPILOT_TOOLS: dict[str, RegisteredTool] = {
    "get_stock_summary": RegisteredTool(
        spec=ToolSpec(
            name="get_stock_summary",
            description=(
                "Get current stock on-hand and reserved quantities by SKU, location, or status."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "sku": {"type": "string"},
                    "location_code": {"type": "string"},
                    "status": {"type": "string"},
                },
            },
        ),
        required_permissions=(Permission.INVENTORY_READ,),
        handler=_tool_stock_summary,
    ),
    "get_expiring_lots": RegisteredTool(
        spec=ToolSpec(
            name="get_expiring_lots",
            description="List inventory lots expiring within N days.",
            parameters={
                "type": "object",
                "properties": {
                    "within_days": {"type": "integer"},
                    "product_sku": {"type": "string"},
                },
            },
        ),
        required_permissions=(Permission.INVENTORY_READ,),
        handler=_tool_expiring_lots,
    ),
    "get_order_status": RegisteredTool(
        spec=ToolSpec(
            name="get_order_status",
            description="Look up Purchase Order (PO) or Sales Order (SO) status by document code.",
            parameters={
                "type": "object",
                "properties": {
                    "doc_type": {"type": "string", "enum": ["PO", "SO"]},
                    "code": {"type": "string"},
                },
                "required": ["doc_type", "code"],
            },
        ),
        required_permissions=(),
        handler=_tool_order_status,
    ),
    "get_work_queue_summary": RegisteredTool(
        spec=ToolSpec(
            name="get_work_queue_summary",
            description="Get counts of active work orders grouped by work_type and status.",
            parameters={
                "type": "object",
                "properties": {
                    "work_type": {"type": "string"},
                    "overdue_only": {"type": "boolean"},
                },
            },
        ),
        required_permissions=(Permission.WORK_READ,),
        handler=_tool_work_queue_summary,
    ),
    "get_open_exceptions": RegisteredTool(
        spec=ToolSpec(
            name="get_open_exceptions",
            description="List open operational exceptions in the warehouse.",
            parameters={
                "type": "object",
                "properties": {
                    "exception_type": {"type": "string"},
                    "limit": {"type": "integer"},
                },
            },
        ),
        required_permissions=(Permission.WORK_READ,),
        handler=_tool_open_exceptions,
    ),
    "get_lot_trace": RegisteredTool(
        spec=ToolSpec(
            name="get_lot_trace",
            description="Trace recent stock ledger movements for a given lot number.",
            parameters={
                "type": "object",
                "properties": {"lot_number": {"type": "string"}},
                "required": ["lot_number"],
            },
        ),
        required_permissions=(Permission.INVENTORY_READ,),
        handler=_tool_lot_trace,
    ),
    "get_asset_maintenance_status": RegisteredTool(
        spec=ToolSpec(
            name="get_asset_maintenance_status",
            description="Check warehouse asset availability and maintenance status.",
            parameters={
                "type": "object",
                "properties": {"asset_code": {"type": "string"}},
            },
        ),
        required_permissions=(Permission.MAINTENANCE_READ,),
        handler=_tool_asset_maintenance_status,
    ),
    "get_demand_forecast": RegisteredTool(
        spec=ToolSpec(
            name="get_demand_forecast",
            description="Get demand forecast, days of supply, and reorder suggestion for a SKU.",
            parameters={
                "type": "object",
                "properties": {
                    "sku": {"type": "string"},
                    "horizon_days": {"type": "integer"},
                },
                "required": ["sku"],
            },
        ),
        required_permissions=(Permission.AI_READ, Permission.INVENTORY_READ),
        handler=_tool_demand_forecast,
    ),
}


def allowed_tool_specs(principal: Principal, warehouse_id: int) -> list[ToolSpec]:
    specs: list[ToolSpec] = []
    for name, tool in COPILOT_TOOLS.items():
        if name == "get_order_status":
            if has_warehouse_permission(
                principal, warehouse_id, Permission.INBOUND_READ
            ) or has_warehouse_permission(principal, warehouse_id, Permission.OUTBOUND_READ):
                specs.append(tool.spec)
            continue
        if all(
            has_warehouse_permission(principal, warehouse_id, p) for p in tool.required_permissions
        ):
            specs.append(tool.spec)
    return specs


async def execute_copilot_tool(
    db: AsyncSession,
    warehouse_id: int,
    principal: Principal,
    name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    tool = COPILOT_TOOLS.get(name)
    if tool is None:
        raise ForbiddenError(f"Unknown or disallowed tool: {name}")
    for perm in tool.required_permissions:
        if not has_warehouse_permission(principal, warehouse_id, perm):
            raise ForbiddenError(f"Missing permission {perm.value} for tool {name}")
    return await tool.handler(db, warehouse_id, principal, arguments)
