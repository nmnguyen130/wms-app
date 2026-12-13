from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings
from app.core.errors import error_response

_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class _PayloadTooLargeError(Exception):
    pass


def _get_header(scope: Scope, name: bytes) -> str:
    for key, value in scope.get("headers", ()):
        if key.lower() == name:
            return value.decode("latin-1")
    return ""


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int | None = None) -> None:
        self.app = app
        self.max_bytes = max_bytes if max_bytes is not None else settings.MAX_REQUEST_BODY_BYTES

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in _WRITE_METHODS:
            await self.app(scope, receive, send)
            return

        declared = _get_header(scope, b"content-length")
        if declared.isdigit() and (len(declared) > 12 or int(declared) > self.max_bytes):
            resp = error_response("Request body is too large", 413, "PAYLOAD_TOO_LARGE")
            await resp(scope, receive, send)
            return

        received_bytes = 0
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received_bytes
            message = await receive()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > self.max_bytes:
                    raise _PayloadTooLargeError()
            return message

        async def track_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, track_send)
        except _PayloadTooLargeError:
            if not response_started:
                resp = error_response("Request body is too large", 413, "PAYLOAD_TOO_LARGE")
                await resp(scope, receive, send)
