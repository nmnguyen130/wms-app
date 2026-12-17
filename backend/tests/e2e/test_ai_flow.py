from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.api import assign_roles, create_warehouse, login
from tests.support.db import ensure_user


async def test_ai_pillar_a_and_copilot_postgres_flow(
    pg_client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    suffix = uuid4().hex[:6].upper()
    pw = "AdminPass123!"
    admin_email = "ai_e2e_admin@wms.example.com"
    admin_id = await ensure_user(
        pg_session_factory, admin_email, pw, "AI Test Admin", is_system_admin=True
    )
    headers = await login(pg_client, admin_email, pw)

    wh_id = await create_warehouse(pg_client, headers, f"WH-AI-{suffix}", "AI Test Warehouse")
    await assign_roles(pg_client, headers, wh_id, admin_id, ["WAREHOUSE_MANAGER"])

    loc_rcv = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/locations",
        headers=headers,
        json={"code": f"RCV-{suffix}", "location_type": "RECEIVING", "can_store_inventory": True},
    )
    assert loc_rcv.status_code == 201
    loc_pick = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/locations",
        headers=headers,
        json={
            "code": f"PK-{suffix}",
            "location_type": "PICKING",
            "can_store_inventory": True,
            "is_pickable": True,
            "pick_sequence": 5,
            "max_capacity": "100.0000",
        },
    )
    assert loc_pick.status_code == 201

    prod_resp = await pg_client.post(
        "/api/v1/products",
        headers=headers,
        json={"sku": f"AI-SKU-{suffix}", "name": "AI Widget", "base_uom": "PCS"},
    )
    assert prod_resp.status_code == 201
    prod_id = prod_resp.json()["id"]

    # 1. Putaway recommendation
    put_resp = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/ai/putaway/recommend",
        headers=headers,
        json={"product_id": prod_id, "qty": "10.0000", "source_location_id": loc_rcv.json()["id"]},
    )
    assert put_resp.status_code == 200
    assert len(put_resp.json()["recommendations"]) >= 1

    # 2. Demand forecast
    fc_resp = await pg_client.get(
        f"/api/v1/warehouses/{wh_id}/ai/forecasts/demand",
        headers=headers,
        params={"product_id": prod_id},
    )
    assert fc_resp.status_code == 200
    assert fc_resp.json()["total"] == 1

    # 3. Anomaly scan & SLA risk
    scan_resp = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/ai/anomalies/scan",
        headers=headers,
        json={"domains": ["INVENTORY", "PICKING", "SUPPLIER_QC", "MAINTENANCE"]},
    )
    assert scan_resp.status_code == 200

    sla_resp = await pg_client.get(
        f"/api/v1/warehouses/{wh_id}/ai/work/sla-risk",
        headers=headers,
    )
    assert sla_resp.status_code == 200

    # 4. Copilot conversation + disabled fallback + usage summary
    conv_resp = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/ai/copilot/conversations",
        headers=headers,
        json={"title": "PG Test"},
    )
    assert conv_resp.status_code == 201
    conv_id = conv_resp.json()["id"]

    msg_resp = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/ai/copilot/conversations/{conv_id}/messages",
        headers=headers,
        json={"content": "Any open exceptions?"},
    )
    assert msg_resp.status_code == 200
    assert msg_resp.json()["fallback_mode"] is True

    usage_resp = await pg_client.get(f"/api/v1/warehouses/{wh_id}/ai/usage", headers=headers)
    assert usage_resp.status_code == 200
    assert usage_resp.json()["total_calls"] >= 1
