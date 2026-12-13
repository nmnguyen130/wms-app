from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.redis import ping_redis

system_router = APIRouter(tags=["System"])
health_router = APIRouter(prefix="/health", tags=["Health"])


@system_router.get("/")
async def info() -> dict[str, str]:
    return {"name": settings.PROJECT_NAME, "version": settings.VERSION}


@health_router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "alive", "version": settings.VERSION}


@health_router.get("/ready")
async def ready(db: AsyncSession = Depends(get_db)) -> JSONResponse:
    redis_ok = await ping_redis()
    try:
        await db.execute(text("SELECT 1"))
    except Exception:
        await db.rollback()
        return JSONResponse(
            {"status": "unhealthy", "database": False, "redis": redis_ok},
            status_code=503,
        )
    return JSONResponse({"status": "ready", "database": True, "redis": redis_ok})
