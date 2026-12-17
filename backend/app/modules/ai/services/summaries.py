import json
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, NotFoundError
from app.modules.ai.providers import LLMMessage, get_ai_provider
from app.modules.ai.schemas import ExceptionAnalyzeResponse, ShiftHandoverResponse
from app.modules.ai.services.guardrails import (
    check_ai_rate_limit,
    check_token_budget,
    log_ai_usage,
)
from app.modules.catalog.models import Lot
from app.modules.inventory.models import StockBalance
from app.modules.work.models import OperationException, WorkOrder, WorkTask
from app.security.rbac import Principal

_RESOLUTION_RULES: dict[str, tuple[str, str, list[str]]] = {
    "SHORT_RECEIPT": (
        "NO_ACTION",
        "Close PO short or contact supplier for remaining quantity.",
        ["Supplier under-shipped against PO line", "Unscanned partial carton at receiving dock"],
    ),
    "OVER_RECEIPT": (
        "SUPPLIER_RETURN",
        "Hold excess quantity in receiving and initiate supplier return or PO amendment.",
        ["Supplier shipped above PO tolerance", "Wrong UOM conversion factor scanned"],
    ),
    "WRONG_ITEM": (
        "SUPPLIER_RETURN",
        "Quarantine wrong SKU and notify procurement for supplier return.",
        ["Supplier mislabeled carton", "Mixed pallet received against single PO line"],
    ),
    "DAMAGED_GOODS": (
        "SCRAP",
        "Move damaged units to QUARANTINE and record scrap or supplier claim.",
        ["Transit handling damage", "Forklift/racking impact during putaway"],
    ),
    "QC_FAILED": (
        "SUPPLIER_RETURN",
        "Keep rejected lot in QUARANTINE and initiate supplier return.",
        ["Lot failed quality inspection criteria", "Temperature/expiry non-compliance"],
    ),
    "SHORT_PICK": (
        "REALLOCATE",
        "Reallocate shortfall from alternate AVAILABLE bin and schedule spot count.",
        ["Unrecorded stock movement or prior mis-pick", "Damaged units skipped by picker"],
    ),
    "LOCATION_EMPTY": (
        "RECOUNT",
        "Create SPOT cycle count for source bin before releasing reservation or adjusting.",
        ["Phantom inventory in bin", "Stock relocated without recording MOVE work order"],
    ),
    "COUNT_VARIANCE": (
        "ADJUSTMENT",
        "Verify with recount; if confirmed, post inventory adjustment with COUNT_VARIANCE.",
        ["Unposted receipt/adjustment", "UOM counting mismatch (e.g. CASE vs PCS)"],
    ),
    "MISSING_INVENTORY": (
        "ADJUSTMENT",
        "Investigate staging/adjacent bins; post LOSS adjustment if unrecovered.",
        ["Staged goods misplaced before dispatch", "Unrecorded shrinkage"],
    ),
    "DELIVERY_FAILED": (
        "REDISPATCH",
        "Schedule re-dispatch on next delivery trip or create customer return.",
        ["Customer unavailable at delivery window", "Incorrect ship-to address"],
    ),
}


async def analyze_exception(
    db: AsyncSession,
    warehouse_id: int,
    exception_id: int,
    principal: Principal,
) -> ExceptionAnalyzeResponse:
    exc_row = (
        await db.execute(
            select(OperationException).where(
                OperationException.warehouse_id == warehouse_id,
                OperationException.id == exception_id,
            )
        )
    ).scalar_one_or_none()
    if exc_row is None:
        raise NotFoundError(f"Operation exception {exception_id} not found")

    past_rows = (
        (
            await db.execute(
                select(OperationException)
                .where(
                    OperationException.warehouse_id == warehouse_id,
                    OperationException.exception_type == exc_row.exception_type,
                    OperationException.status == "RESOLVED",
                    OperationException.id != exc_row.id,
                )
                .order_by(OperationException.resolved_at.desc())
                .limit(5)
            )
        )
        .scalars()
        .all()
    )
    similar = [
        {
            "id": p.id,
            "code": p.code,
            "resolution_type": p.resolution_type,
            "resolution_note": p.resolution_note,
        }
        for p in past_rows
    ]

    default_res_type, default_note, default_hypotheses = _RESOLUTION_RULES.get(
        exc_row.exception_type,
        ("OTHER", "Review exception details and record resolution.", ["Operational deviation"]),
    )

    provider = get_ai_provider()
    if provider is None:
        return ExceptionAnalyzeResponse(
            exception_id=exc_row.id,
            exception_code=exc_row.code,
            exception_type=exc_row.exception_type,
            root_cause_hypotheses=default_hypotheses,
            suggested_resolution_type=default_res_type,
            draft_resolution_note=default_note,
            similar_past_exceptions=similar,
            confidence_score=0.75,
            fallback_mode=True,
        )

    await check_ai_rate_limit(warehouse_id, principal.id, "copilot", "30/minute")
    await check_token_budget(warehouse_id)

    prompt = (
        "Analyze this WMS exception and return JSON with keys: "
        "root_cause_hypotheses (list of strings), suggested_resolution_type "
        "(RECOUNT|REALLOCATE|BACKORDER|ADJUSTMENT|SUPPLIER_RETURN|SCRAP|REDISPATCH|NO_ACTION|OTHER),"
        " draft_resolution_note (string), confidence_score (0..1).\n"
        f"Exception: {exc_row.exception_type} | {exc_row.description} | "
        f"expected={exc_row.expected_qty} actual={exc_row.actual_qty} | past={json.dumps(similar)}"
    )
    t0 = time.monotonic()
    try:
        resp = await provider.complete(
            [LLMMessage(role="user", content=prompt)], json_mode=True, max_tokens=512
        )
        parsed = json.loads(resp.content)
        await log_ai_usage(
            db,
            warehouse_id=warehouse_id,
            actor_id=principal.id,
            feature="EXCEPTION_SUMMARY",
            provider=provider.name,
            model=resp.model,
            status="SUCCESS",
            prompt_tokens=resp.prompt_tokens,
            completion_tokens=resp.completion_tokens,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
        return ExceptionAnalyzeResponse(
            exception_id=exc_row.id,
            exception_code=exc_row.code,
            exception_type=exc_row.exception_type,
            root_cause_hypotheses=list(parsed.get("root_cause_hypotheses") or default_hypotheses),
            suggested_resolution_type=str(
                parsed.get("suggested_resolution_type") or default_res_type
            ),
            draft_resolution_note=str(parsed.get("draft_resolution_note") or default_note),
            similar_past_exceptions=similar,
            confidence_score=float(parsed.get("confidence_score") or 0.8),
            fallback_mode=False,
        )
    except Exception:
        return ExceptionAnalyzeResponse(
            exception_id=exc_row.id,
            exception_code=exc_row.code,
            exception_type=exc_row.exception_type,
            root_cause_hypotheses=default_hypotheses,
            suggested_resolution_type=default_res_type,
            draft_resolution_note=default_note,
            similar_past_exceptions=similar,
            confidence_score=0.75,
            fallback_mode=True,
        )


async def generate_shift_handover(
    db: AsyncSession,
    warehouse_id: int,
    principal: Principal,
    from_at: datetime,
    to_at: datetime,
) -> ShiftHandoverResponse:
    if to_at <= from_at:
        raise BadRequestError("to_at must be after from_at")

    completed_orders = int(
        (
            await db.execute(
                select(func.count(WorkOrder.id)).where(
                    WorkOrder.warehouse_id == warehouse_id,
                    WorkOrder.status == "COMPLETED",
                    WorkOrder.completed_at >= from_at,
                    WorkOrder.completed_at <= to_at,
                )
            )
        ).scalar_one()
    )
    completed_tasks = int(
        (
            await db.execute(
                select(func.count(WorkTask.id)).where(
                    WorkTask.warehouse_id == warehouse_id,
                    WorkTask.status == "COMPLETED",
                    WorkTask.executed_at >= from_at,
                    WorkTask.executed_at <= to_at,
                )
            )
        ).scalar_one()
    )
    now = datetime.now(UTC)
    overdue_orders = int(
        (
            await db.execute(
                select(func.count(WorkOrder.id)).where(
                    WorkOrder.warehouse_id == warehouse_id,
                    WorkOrder.status.in_(("OPEN", "ASSIGNED", "IN_PROGRESS", "PENDING_REVIEW")),
                    WorkOrder.due_at.is_not(None),
                    WorkOrder.due_at < now,
                )
            )
        ).scalar_one()
    )
    open_exceptions = int(
        (
            await db.execute(
                select(func.count(OperationException.id)).where(
                    OperationException.warehouse_id == warehouse_id,
                    OperationException.status == "OPEN",
                )
            )
        ).scalar_one()
    )
    expiring_soon = int(
        (
            await db.execute(
                select(func.count(StockBalance.id))
                .join(Lot, Lot.id == StockBalance.lot_id)
                .where(
                    StockBalance.warehouse_id == warehouse_id,
                    StockBalance.on_hand_qty > 0,
                    Lot.expiry_date.is_not(None),
                    Lot.expiry_date <= date.today() + timedelta(days=14),
                )
            )
        ).scalar_one()
    )
    blocked_qty = (
        await db.execute(
            select(func.coalesce(func.sum(StockBalance.on_hand_qty), 0)).where(
                StockBalance.warehouse_id == warehouse_id,
                StockBalance.status.in_(("QC_HOLD", "QUARANTINE", "DAMAGED")),
                StockBalance.on_hand_qty > 0,
            )
        )
    ).scalar_one()

    metrics: dict[str, Any] = {
        "completed_work_orders": completed_orders,
        "completed_work_tasks": completed_tasks,
        "overdue_work_orders": overdue_orders,
        "open_exceptions": open_exceptions,
        "expiring_lots_14d": expiring_soon,
        "blocked_stock_qty": str(blocked_qty),
    }

    risks: list[str] = []
    if overdue_orders > 0:
        risks.append(f"{overdue_orders} work orders are currently overdue.")
    if open_exceptions > 0:
        risks.append(f"{open_exceptions} open operational exceptions require resolution.")
    if expiring_soon > 0:
        risks.append(f"{expiring_soon} stock balances expire within 14 days.")
    if not risks:
        risks.append("No immediate operational risks flagged.")

    deterministic_narrative = (
        f"Shift summary ({from_at.isoformat()} to {to_at.isoformat()}): "
        f"{completed_orders} work orders and {completed_tasks} tasks completed. "
        f"Pending attention: {overdue_orders} overdue orders, {open_exceptions} open exceptions, "
        f"{blocked_qty} units in QC/Quarantine/Damaged."
    )

    provider = get_ai_provider()
    if provider is None:
        return ShiftHandoverResponse(
            warehouse_id=warehouse_id,
            from_at=from_at,
            to_at=to_at,
            metrics=metrics,
            top_risks=risks,
            narrative_summary=deterministic_narrative,
            fallback_mode=True,
        )

    await check_ai_rate_limit(warehouse_id, principal.id, "copilot", "30/minute")
    await check_token_budget(warehouse_id)

    t0 = time.monotonic()
    try:
        resp = await provider.complete(
            [
                LLMMessage(
                    role="user",
                    content=(
                        "Write a concise 3-sentence warehouse shift handover brief "
                        f"from metrics: {json.dumps(metrics)} and risks: {json.dumps(risks)}"
                    ),
                )
            ],
            max_tokens=300,
        )
        await log_ai_usage(
            db,
            warehouse_id=warehouse_id,
            actor_id=principal.id,
            feature="SHIFT_HANDOVER",
            provider=provider.name,
            model=resp.model,
            status="SUCCESS",
            prompt_tokens=resp.prompt_tokens,
            completion_tokens=resp.completion_tokens,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
        return ShiftHandoverResponse(
            warehouse_id=warehouse_id,
            from_at=from_at,
            to_at=to_at,
            metrics=metrics,
            top_risks=risks,
            narrative_summary=resp.content.strip() or deterministic_narrative,
            fallback_mode=False,
        )
    except Exception:
        return ShiftHandoverResponse(
            warehouse_id=warehouse_id,
            from_at=from_at,
            to_at=to_at,
            metrics=metrics,
            top_risks=risks,
            narrative_summary=deterministic_narrative,
            fallback_mode=True,
        )
