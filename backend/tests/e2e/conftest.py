from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.db import make_engine_and_session_factory, make_pg_app


@pytest.fixture(scope="session")
async def pg_session_factory() -> AsyncGenerator[async_sessionmaker[AsyncSession]]:
    engine, session_factory = make_engine_and_session_factory()
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:
        await engine.dispose()
        pytest.skip(f"PostgreSQL not reachable for E2E tests: {exc}")

    try:
        yield session_factory
    finally:
        await engine.dispose()


@pytest.fixture
async def pg_client(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncClient]:
    app = make_pg_app(pg_session_factory)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
