import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.context import get_current_context
from app.core.errors import RateLimitedError
from app.core.redis import get_redis
from app.modules.ai.models import AIUsageLog

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d[\d\s-]{7,}\d)(?!\d)")


def redact_sensitive_text(text: str) -> str:
    text = _EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    return _PHONE_RE.sub("[REDACTED_PHONE]", text)


def _parse_rate_limit(spec: str) -> tuple[int, int]:
    raw_count, _, raw_unit = spec.strip().partition("/")
    count = max(1, int(raw_count))
    unit = raw_unit.lower()
    window = 60 if unit.startswith("min") else 3600 if unit.startswith("hour") else 60
    return count, window


async def check_ai_rate_limit(
    warehouse_id: int,
    user_id: int,
    bucket: str,
    limit_spec: str,
) -> None:
    redis = get_redis()
    if redis is None:
        return
    limit, window = _parse_rate_limit(limit_spec)
    key = f"wms:ai:rl:{bucket}:{warehouse_id}:{user_id}"
    try:
        current = await redis.incr(key)
        if current == 1:
            await redis.expire(key, window)
        if current > limit:
            ttl = await redis.ttl(key)
            raise RateLimitedError(
                f"AI rate limit exceeded for {bucket}",
                retry_after=max(1, int(ttl)) if ttl and ttl > 0 else window,
            )
    except RedisError:
        return


def _budget_key(warehouse_id: int) -> str:
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    return f"wms:ai:budget:{warehouse_id}:{day}"


async def get_daily_tokens_used(warehouse_id: int) -> int:
    redis = get_redis()
    if redis is None:
        return 0
    try:
        val = await redis.get(_budget_key(warehouse_id))
        return int(val) if val else 0
    except (RedisError, ValueError):
        return 0


async def check_token_budget(warehouse_id: int) -> None:
    used = await get_daily_tokens_used(warehouse_id)
    if used >= settings.AI_DAILY_TOKEN_BUDGET_PER_WAREHOUSE:
        raise RateLimitedError(
            "Daily AI token budget exceeded for this warehouse", retry_after=3600
        )


async def record_token_usage(warehouse_id: int, total_tokens: int) -> None:
    if total_tokens <= 0:
        return
    redis = get_redis()
    if redis is None:
        return
    key = _budget_key(warehouse_id)
    try:
        val = await redis.incrby(key, total_tokens)
        if val == total_tokens:
            await redis.expire(key, 90_000)
    except RedisError:
        return


def estimate_cost_usd(prompt_tokens: int, completion_tokens: int, model: str) -> Decimal:
    # Conservative blended token pricing (USD per 1M tokens)
    m = model.lower()
    if "pro" in m or "4o" in m and "mini" not in m:
        in_rate, out_rate = Decimal("1.25"), Decimal("5.00")
    else:
        in_rate, out_rate = Decimal("0.15"), Decimal("0.60")
    cost = (Decimal(prompt_tokens) * in_rate + Decimal(completion_tokens) * out_rate) / Decimal(
        1_000_000
    )
    return cost.quantize(Decimal("0.000001"))


async def log_ai_usage(
    db: AsyncSession,
    *,
    warehouse_id: int,
    actor_id: int,
    feature: str,
    provider: str,
    model: str,
    status: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    latency_ms: int = 0,
    error_code: str | None = None,
) -> AIUsageLog:
    ctx = get_current_context()
    entry = AIUsageLog(
        warehouse_id=warehouse_id,
        actor_id=actor_id,
        feature=feature,
        provider=provider,
        model=model,
        status=status,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        estimated_cost_usd=estimate_cost_usd(prompt_tokens, completion_tokens, model),
        latency_ms=latency_ms,
        request_id=ctx.request_id if ctx else None,
        error_code=error_code,
    )
    db.add(entry)
    await db.flush()
    await record_token_usage(warehouse_id, prompt_tokens + completion_tokens)
    return entry


async def get_cached_json(key: str) -> Any | None:
    redis = get_redis()
    if redis is None:
        return None
    try:
        raw = await redis.get(key)
        return json.loads(raw) if raw else None
    except (RedisError, json.JSONDecodeError):
        return None


async def set_cached_json(key: str, payload: Any, ttl_seconds: int | None = None) -> None:
    redis = get_redis()
    if redis is None:
        return
    ttl = ttl_seconds or settings.AI_CACHE_TTL_SECONDS
    try:
        await redis.setex(key, ttl, json.dumps(payload, default=str))
    except (RedisError, TypeError):
        return
