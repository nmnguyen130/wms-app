import asyncio
import random
from collections.abc import AsyncGenerator, Awaitable, Callable

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings

_RETRYABLE_SQLSTATES = frozenset({"40P01", "40001"})

engine = create_async_engine(
    settings.database_url,
    pool_pre_ping=True,
    echo=settings.DEBUG,
    hide_parameters=True,
)

session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


class Base(DeclarativeBase):
    pass


async def run_with_retry[T](
    db: AsyncSession,
    fn: Callable[[], Awaitable[T]],
    max_attempts: int = 3,
    base_delay: float = 0.02,
) -> T:
    """Retry transient PostgreSQL deadlock (40P01) or serialization (40001) errors."""
    for attempt in range(1, max_attempts + 1):
        try:
            return await fn()
        except DBAPIError as exc:
            sqlstate = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
            if sqlstate in _RETRYABLE_SQLSTATES and attempt < max_attempts:
                await db.rollback()
                await asyncio.sleep(base_delay * attempt + random.uniform(0, base_delay))
                continue
            raise
    raise RuntimeError("Unreachable retry loop")


async def get_db() -> AsyncGenerator[AsyncSession]:
    async with session_factory() as session:
        try:
            yield session
            if session.in_transaction():
                await session.commit()
        except Exception:
            await session.rollback()
            raise


async def dispose_db() -> None:
    await engine.dispose()
