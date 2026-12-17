from collections.abc import AsyncGenerator
from pathlib import Path

from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.database import get_db
from app.main import create_app
from app.modules.auth.models import User
from app.modules.auth.service import resolve_principal
from app.security.passwords import hash_password


def load_env_db_url() -> str:
    env_map: dict[str, str] = {}
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env_map[k.strip()] = v.strip()
    if env_map.get("DATABASE_URL"):
        return env_map["DATABASE_URL"]
    return URL.create(
        "postgresql+asyncpg",
        username=env_map.get("POSTGRES_USER", "wms_app"),
        password=env_map.get("POSTGRES_PASSWORD", "devpass"),
        host=env_map.get("POSTGRES_HOST", "localhost"),
        port=int(env_map.get("POSTGRES_PORT", "5432")),
        database=env_map.get("POSTGRES_DB", "wms"),
    ).render_as_string(hide_password=False)


def make_engine_and_session_factory() -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(load_env_db_url(), pool_pre_ping=True, pool_size=20)
    session_factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    return engine, session_factory


def make_pg_app(session_factory: async_sessionmaker[AsyncSession]) -> FastAPI:
    app = create_app(principal_resolver=resolve_principal)

    async def _override_get_db() -> AsyncGenerator[AsyncSession]:
        async with session_factory() as session:
            try:
                yield session
                if session.in_transaction():
                    await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = _override_get_db
    return app


async def ensure_user(
    session_factory: async_sessionmaker[AsyncSession],
    email: str,
    password: str,
    full_name: str,
    *,
    is_system_admin: bool = False,
) -> int:
    async with session_factory() as db:
        user = (
            await db.execute(select(User).where(func.lower(User.email) == email.lower()))
        ).scalar_one_or_none()
        if user is None:
            user = User(
                email=email.lower(),
                password_hash=hash_password(password),
                full_name=full_name,
                is_system_admin=is_system_admin,
                is_active=True,
            )
            db.add(user)
            await db.commit()
            await db.refresh(user)
        return user.id
