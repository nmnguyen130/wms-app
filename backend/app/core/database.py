from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings


def _make_engine(url: str, pool_size: int, max_overflow: int) -> AsyncEngine:
    return create_async_engine(
        url,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        echo=settings.DEBUG,
    )


# App role - subject to RLS
engine = _make_engine(
    settings.DATABASE_URL,
    settings.DATABASE_POOL_SIZE,
    settings.DATABASE_MAX_OVERFLOW,
)

# Owner role - BYPASSRLS (migrations, system jobs, super-admin)
owner_engine = _make_engine(
    settings.DATABASE_URL_OWNER,
    settings.DATABASE_OWNER_POOL_SIZE,
    settings.DATABASE_OWNER_MAX_OVERFLOW,
)

session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)

owner_session_factory = async_sessionmaker(
    owner_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Request-scoped session (app role, RLS applies)."""
    async with session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_db_owner() -> AsyncGenerator[AsyncSession, None]:
    """Owner session (BYPASSRLS). Use sparingly."""
    async with owner_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def dispose_engines() -> None:
    await engine.dispose()
    await owner_engine.dispose()
