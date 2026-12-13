import time
from dataclasses import dataclass

from redis.exceptions import RedisError
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import settings
from app.core.errors import error_response
from app.core.redis import get_redis

_PERIOD_SECONDS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}
_LUA_INCR = (
    "local n = redis.call('INCR', KEYS[1]); "
    "if n == 1 then redis.call('EXPIREAT', KEYS[1], ARGV[1]) end; "
    "return n"
)


@dataclass(frozen=True, slots=True)
class _RateRule:
    bucket: str
    limit: int
    seconds: int


def _parse_rule(bucket: str, policy: str) -> _RateRule:
    size, period = policy.strip().lower().split("/", 1)
    seconds = _PERIOD_SECONDS[period.strip().removesuffix("s")]
    return _RateRule(bucket=bucket, limit=int(size), seconds=seconds)


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._counts: dict[str, tuple[int, int]] = {}
        prefix = settings.API_V1_STR
        self._exempt = frozenset(
            {
                "/",
                "/health",
                "/metrics",
                f"{prefix}/openapi.json",
                f"{prefix}/docs",
                f"{prefix}/redoc",
                f"{prefix}/health",
                f"{prefix}/health/live",
                f"{prefix}/health/ready",
            }
        )
        self._default_rule = _parse_rule("default", settings.RATE_LIMIT_DEFAULT)
        self._route_rules = {
            f"{prefix}/auth/login": _parse_rule("login", settings.RATE_LIMIT_LOGIN),
            f"{prefix}/auth/refresh": _parse_rule("refresh", settings.RATE_LIMIT_REFRESH),
        }

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] == "OPTIONS"
            or not settings.RATE_LIMIT_ENABLED
            or scope["path"] in self._exempt
        ):
            await self.app(scope, receive, send)
            return

        rule = self._route_rules.get(scope["path"], self._default_rule)
        now = int(time.time())
        expiry = (now // rule.seconds + 1) * rule.seconds
        client = scope.get("client")
        client_ip = client[0] if client else "unknown"
        key = f"wms:rate:{rule.bucket}:{client_ip}:{expiry}"

        count = await self._increment(key, expiry, now, rule.bucket)
        if count > rule.limit:
            resp = error_response(
                "Too many requests",
                429,
                "RATE_LIMITED",
                headers={"Retry-After": str(max(1, expiry - now))},
            )
            await resp(scope, receive, send)
            return

        await self.app(scope, receive, send)

    async def _increment(self, key: str, expiry: int, now: int, bucket: str) -> int:
        if (redis := get_redis()) is not None:
            try:
                return int(await redis.eval(_LUA_INCR, 1, key, expiry))
            except (RedisError, OSError):
                pass

        if len(self._counts) >= 4096:
            self._counts = {k: v for k, v in self._counts.items() if v[1] > now}
            if len(self._counts) >= 4096 and key not in self._counts:
                key = f"overflow:{bucket}"

        count, prev_expiry = self._counts.get(key, (0, 0))
        next_count = (count if prev_expiry > now else 0) + 1
        self._counts[key] = (next_count, expiry)
        return next_count
