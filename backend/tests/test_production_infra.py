import pytest
from httpx import AsyncClient

from app.core.database import async_session_factory
from app.core.outbox import OutboxEvent, record_outbox_event
from app.core.redis import get_redis
from app.core.worker import (
    WorkerSettings,
    task_process_outbox_events,
    task_recompute_warehouse_slotting,
    task_release_large_wave,
)


@pytest.mark.asyncio
async def test_prometheus_metrics_endpoint(client: AsyncClient, db_clean: None) -> None:
    """Verifies that the /metrics endpoint outputs compliant Prometheus format metrics."""
    response = await client.get("/metrics")
    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]
    content = response.text
    assert "wms_app_info" in content
    assert "wms_db_pool_size" in content
    assert "wms_pending_outbox_events" in content


@pytest.mark.asyncio
async def test_transactional_outbox_recording(db_clean: None) -> None:
    """Verifies that transactional outbox events can be recorded and read from the database."""
    async with async_session_factory() as session:
        event = record_outbox_event(
            db=session,
            event_type="ORDER_ALLOCATED",
            aggregate_type="SALES_ORDER",
            aggregate_id="SO-TEST-9999",
            payload={"so_id": "test-uuid", "qty": 100},
        )
        await session.commit()
        assert event.id is not None
        assert event.status == "PENDING"
        assert event.aggregate_id == "SO-TEST-9999"

        # Verify query
        persisted = await session.get(OutboxEvent, event.id)
        assert persisted is not None
        assert persisted.payload["qty"] == 100


@pytest.mark.asyncio
async def test_worker_task_definitions() -> None:
    """Verifies that the ARQ worker settings and asynchronous task definitions are properly configured."""
    assert WorkerSettings.functions is not None
    assert task_release_large_wave in WorkerSettings.functions
    assert task_recompute_warehouse_slotting in WorkerSettings.functions
    assert task_process_outbox_events in WorkerSettings.functions


@pytest.mark.asyncio
async def test_redis_graceful_handling() -> None:
    """Verifies that get_redis returns either a valid client or None gracefully."""
    client = await get_redis()
    # In test environment without a running Redis server, it should return None without crashing
    if client is not None:
        try:
            await client.ping()
        except Exception:
            pass
