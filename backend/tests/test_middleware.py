from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from app.api.middleware import BodyLimitMiddleware, RateLimitMiddleware, RequestContextMiddleware
from app.core.config import settings


def _make_echo_app(max_bytes: int = 32) -> FastAPI:
    app = FastAPI()

    @app.post("/echo")
    async def echo(request: Request) -> dict[str, int]:
        body = await request.body()
        return {"size": len(body)}

    @app.get("/ping")
    async def ping() -> dict[str, bool]:
        return {"ok": True}

    app.add_middleware(BodyLimitMiddleware, max_bytes=max_bytes)
    app.add_middleware(RequestContextMiddleware)
    return app


async def test_request_context_headers(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health/live", headers={"X-Request-ID": "req-123"})
    assert response.status_code == 200
    assert response.headers["x-request-id"] == "req-123"
    assert "x-process-time-ms" in response.headers
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"


async def test_body_limit_rejects_oversized_payload() -> None:
    app = _make_echo_app(max_bytes=16)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        ok = await ac.post("/echo", content=b"12345")
        assert ok.status_code == 200
        assert ok.json() == {"size": 5}

        too_big = await ac.post("/echo", content=b"x" * 32)
        assert too_big.status_code == 413
        assert too_big.json()["code"] == "PAYLOAD_TOO_LARGE"


async def test_body_limit_rejects_streamed_payload() -> None:
    app = _make_echo_app(max_bytes=10)

    async def _chunks():
        yield b"123456"
        yield b"789012"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.post("/echo", content=_chunks())
        assert response.status_code == 413
        assert response.json()["code"] == "PAYLOAD_TOO_LARGE"


async def test_rate_limit_enforced(monkeypatch) -> None:
    monkeypatch.setattr(settings, "RATE_LIMIT_DEFAULT", "2/minute")
    app = FastAPI()

    @app.get("/limited")
    async def limited() -> dict[str, bool]:
        return {"ok": True}

    app.add_middleware(RateLimitMiddleware)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        assert (await ac.get("/limited")).status_code == 200
        assert (await ac.get("/limited")).status_code == 200
        blocked = await ac.get("/limited")
        assert blocked.status_code == 429
        assert blocked.json()["code"] == "RATE_LIMITED"
        assert int(blocked.headers["retry-after"]) >= 1
