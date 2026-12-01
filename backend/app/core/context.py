from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import UUID


@dataclass(slots=True)
class RequestContext:
    request_id: str
    client_ip: str | None = None
    user_id: UUID | None = None


_request_context: ContextVar[RequestContext | None] = ContextVar(
    "request_context",
    default=None,
)


def get_current_context() -> RequestContext | None:
    return _request_context.get()


@contextmanager
def bind_context(ctx: RequestContext) -> Iterator[None]:
    token = _request_context.set(ctx)
    try:
        yield
    finally:
        _request_context.reset(token)
