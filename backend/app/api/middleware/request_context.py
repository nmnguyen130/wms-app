import re
import time
from uuid import uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings
from app.core.context import RequestContext, bind_context

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _get_header(scope: Scope, name: bytes) -> str:
    for key, value in scope.get("headers", ()):
        if key.lower() == name:
            return value.decode("latin-1")
    return ""


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        raw_id = _get_header(scope, b"x-request-id")
        request_id = raw_id if _REQUEST_ID_RE.fullmatch(raw_id) else str(uuid4())
        client = scope.get("client")
        ctx = RequestContext(request_id=request_id, client_ip=client[0] if client else None)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                elapsed_ms = f"{(time.perf_counter() - started) * 1000:.2f}".encode()
                extra = {
                    b"x-request-id": request_id.encode(),
                    b"x-process-time-ms": elapsed_ms,
                    b"x-content-type-options": b"nosniff",
                    b"x-frame-options": b"DENY",
                    b"referrer-policy": b"no-referrer",
                }
                if settings.is_production:
                    extra[b"strict-transport-security"] = b"max-age=31536000"
                existing = [(k, v) for k, v in message.get("headers", ()) if k.lower() not in extra]
                message["headers"] = [*existing, *extra.items()]
            await send(message)

        with bind_context(ctx):
            await self.app(scope, receive, send_with_headers)
