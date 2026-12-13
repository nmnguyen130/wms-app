import os

os.environ.setdefault("ENVIRONMENT", "testing")
os.environ.setdefault("POSTGRES_PASSWORD", "test-password")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-key-at-least-32-bytes-long")
os.environ.setdefault("RATE_LIMIT_ENABLED", "true")

from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.main import create_app


class _FakeSession:
    async def execute(self, _stmt):
        return 1

    async def rollback(self) -> None:
        return None


@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient]:
    app = create_app()

    async def _override_db() -> AsyncGenerator[_FakeSession]:
        yield _FakeSession()

    app.dependency_overrides[get_db] = _override_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
