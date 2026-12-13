from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.main import create_app


async def test_root_info(client: AsyncClient) -> None:
    response = await client.get("/")
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "WMS Backend API"
    assert body["version"] == "0.1.0"


async def test_health_live(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json()["status"] == "alive"


async def test_health_ready_ok(client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_ping() -> bool:
        return True

    monkeypatch.setattr("app.api.health.ping_redis", _fake_ping)
    response = await client.get("/api/v1/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": True, "redis": True}


async def test_health_ready_db_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FailingSession:
        def __init__(self) -> None:
            self.rolled_back = False

        async def execute(self, _stmt) -> None:
            raise RuntimeError("db down")

        async def rollback(self) -> None:
            self.rolled_back = True

    app = create_app()

    async def _override_db() -> AsyncGenerator[_FailingSession]:
        yield _FailingSession()

    async def _fake_ping() -> bool:
        return False

    app.dependency_overrides[get_db] = _override_db
    monkeypatch.setattr("app.api.health.ping_redis", _fake_ping)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "unhealthy", "database": False, "redis": False}
