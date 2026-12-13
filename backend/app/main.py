from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from app.api.health import system_router
from app.api.middleware import BodyLimitMiddleware, RateLimitMiddleware, RequestContextMiddleware
from app.api.router import api_router
from app.core.config import settings
from app.core.database import dispose_db
from app.core.errors import register_exception_handlers
from app.core.logging import setup_logging
from app.core.redis import close_redis, init_redis
from app.modules.auth.service import resolve_principal
from app.security.rbac import PrincipalResolver


@asynccontextmanager
async def lifespan(_app: FastAPI):
    setup_logging()
    await init_redis()
    try:
        yield
    finally:
        await close_redis()
        await dispose_db()


def create_app(principal_resolver: PrincipalResolver | None = None) -> FastAPI:
    prefix = settings.API_V1_STR
    docs_enabled = not settings.is_production

    app = FastAPI(
        title=settings.PROJECT_NAME,
        version=settings.VERSION,
        openapi_url=f"{prefix}/openapi.json" if docs_enabled else None,
        docs_url=f"{prefix}/docs" if docs_enabled else None,
        redoc_url=f"{prefix}/redoc" if docs_enabled else None,
        lifespan=lifespan,
    )
    app.state.principal_resolver = principal_resolver or resolve_principal

    register_exception_handlers(app)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware)

    app.include_router(system_router)
    app.include_router(api_router, prefix=prefix)

    return app


app = create_app()
