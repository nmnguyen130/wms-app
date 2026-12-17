from datetime import datetime
from decimal import Decimal

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.ai.models import AIUsageLog
from app.modules.ai.schemas import AIUsageFeatureBreakdown, AIUsageSummaryResponse
from app.modules.ai.services.guardrails import get_daily_tokens_used


async def get_ai_usage_summary(
    db: AsyncSession,
    warehouse_id: int,
    *,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
) -> AIUsageSummaryResponse:
    stmt = select(
        AIUsageLog.feature,
        func.count(AIUsageLog.id).label("calls"),
        func.sum(case((AIUsageLog.status != "SUCCESS", 1), else_=0)).label("errors"),
        func.coalesce(func.sum(AIUsageLog.prompt_tokens), 0).label("pt"),
        func.coalesce(func.sum(AIUsageLog.completion_tokens), 0).label("ct"),
        func.coalesce(func.sum(AIUsageLog.estimated_cost_usd), 0).label("cost"),
    ).where(AIUsageLog.warehouse_id == warehouse_id)

    if from_date is not None:
        stmt = stmt.where(AIUsageLog.created_at >= from_date)
    if to_date is not None:
        stmt = stmt.where(AIUsageLog.created_at <= to_date)

    rows = (await db.execute(stmt.group_by(AIUsageLog.feature))).all()

    total_calls = sum(int(r.calls) for r in rows)
    error_calls = sum(int(r.errors) for r in rows)
    total_pt = sum(int(r.pt) for r in rows)
    total_ct = sum(int(r.ct) for r in rows)
    total_cost = sum((Decimal(r.cost) for r in rows), Decimal("0"))

    used_today = await get_daily_tokens_used(warehouse_id)
    remaining = max(0, settings.AI_DAILY_TOKEN_BUDGET_PER_WAREHOUSE - used_today)

    return AIUsageSummaryResponse(
        warehouse_id=warehouse_id,
        total_calls=total_calls,
        error_calls=error_calls,
        total_prompt_tokens=total_pt,
        total_completion_tokens=total_ct,
        total_estimated_cost_usd=total_cost.quantize(Decimal("0.000001")),
        daily_token_budget=settings.AI_DAILY_TOKEN_BUDGET_PER_WAREHOUSE,
        daily_tokens_used_today=used_today,
        daily_tokens_remaining=remaining,
        by_feature=[
            AIUsageFeatureBreakdown(
                feature=r.feature,
                calls=int(r.calls),
                prompt_tokens=int(r.pt),
                completion_tokens=int(r.ct),
                estimated_cost_usd=Decimal(r.cost).quantize(Decimal("0.000001")),
            )
            for r in rows
        ],
    )
