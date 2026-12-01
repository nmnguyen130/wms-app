import math
import re
import time
import uuid
from functools import lru_cache

from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings
from app.core.context import RequestContext, bind_context, get_current_context
from app.core.redis import get_redis

_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
_SECURITY_HEADERS = {
    b"x-content-type-options": b"nosniff",
    b"x-frame-options": b"DENY",
    b"referrer-policy": b"no-referrer",
}
_PERIOD_SECONDS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}
_POLICY_RE = re.compile(r"^(\d+)\s*/\s*(second|minute|hour|day)s?$", re.IGNORECASE)


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started_at = time.perf_counter()
        headers = dict(scope.get("headers", []))
        raw_id = headers.get(b"x-request-id", b"").decode("latin-1")
        request_id = raw_id if _REQUEST_ID_RE.fullmatch(raw_id) else str(uuid.uuid4())
        client = scope.get("client")
        context = RequestContext(
            request_id=request_id,
            client_ip=client[0] if client else None,
        )

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                managed = {b"x-request-id", b"x-process-time-ms", *_SECURITY_HEADERS}
                if settings.ENVIRONMENT == "production":
                    managed.add(b"strict-transport-security")
                response_headers = [
                    (k, v) for k, v in message.get("headers", []) if k.lower() not in managed
                ]
                response_headers.extend(_SECURITY_HEADERS.items())
                response_headers.extend([
                    (b"x-request-id", request_id.encode("ascii")),
                    (b"x-process-time-ms", f"{(time.perf_counter() - started_at) * 1000:.2f}".encode()),
                ])
                if settings.ENVIRONMENT == "production":
                    response_headers.append((b"strict-transport-security", b"max-age=31536000"))
                message["headers"] = response_headers
            await send(message)

        with bind_context(context):
            await self.app(scope, receive, send_with_headers)


@lru_cache(maxsize=16)
def parse_policy(policy: str) -> tuple[int, int]:
    m = _POLICY_RE.match(policy.strip())
    if not m:
        raise ValueError(f"Invalid rate limit policy: {policy!r}")
    return int(m.group(1)), _PERIOD_SECONDS[m.group(2).lower().rstrip("s")]


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not settings.RATE_LIMIT_ENABLED:
            await self.app(scope, receive, send)
            return

        path = scope["path"]
        if scope["method"] == "OPTIONS" or self._is_exempt(path):
            await self.app(scope, receive, send)
            return

        context = get_current_context()
        client_ip = context.client_ip if context and context.client_ip else "unknown"
        limit, window = parse_policy(self._policy_for(path))
        window_start = int(time.time()) // window
        key = f"rl:{self._bucket(path)}:{client_ip}:{window_start}"

        try:
            redis = get_redis()
            count = await redis.incr(key)
            if count == 1:
                await redis.expire(key, window)
        except Exception:
            await self.app(scope, receive, send)
            return

        if count <= limit:
            await self.app(scope, receive, send)
            return

        reset_at = (window_start + 1) * window
        retry_after = max(1, math.ceil(reset_at - time.time()))
        response = JSONResponse(
            status_code=429,
            content={
                "detail": "Too many requests",
                "error_code": "RATE_LIMITED",
                "status_code": 429,
                "request_id": context.request_id if context else None,
            },
            headers={
                "Retry-After": str(retry_after),
                "X-RateLimit-Limit": str(limit),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_at),
            },
        )
        await response(scope, receive, send)

    @staticmethod
    def _is_exempt(path: str) -> bool:
        api = settings.API_V1_STR
        return path in {
            "/", "/docs", "/redoc", "/openapi.json", "/health",
            f"{api}/health", f"{api}/docs", f"{api}/redoc", f"{api}/openapi.json",
        }

    @staticmethod
    def _policy_for(path: str) -> str:
        api = settings.API_V1_STR
        if path == f"{api}/auth/login":
            return settings.RATE_LIMIT_LOGIN
        if path == f"{api}/auth/refresh":
            return settings.RATE_LIMIT_REFRESH
        return settings.RATE_LIMIT_DEFAULT

    @staticmethod
    def _bucket(path: str) -> str:
        return "auth" if path.startswith(f"{settings.API_V1_STR}/auth/") else "default"
