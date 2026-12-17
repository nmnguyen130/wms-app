from datetime import date
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.api import assert_integrity_healthy, assign_roles, create_warehouse, login
from tests.support.db import ensure_user


async def test_assets_plans_maintenance_and_downtime(
    pg_client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    suffix = uuid4().hex[:8].upper()
    pw = "StrongPass123!"
    wm_email = f"p3-wm-{suffix}@example.com"
    tech_email = f"p3-tech-{suffix}@example.com"
    wm_id = await ensure_user(pg_session_factory, wm_email, pw, "P3 Manager", is_system_admin=True)
    tech_id = await ensure_user(pg_session_factory, tech_email, pw, "P3 Tech")

    wm_hdr = await login(pg_client, wm_email, pw)
    wh_id = await create_warehouse(pg_client, wm_hdr, f"P3-{suffix}", "Phase 3 WH")
    await assign_roles(pg_client, wm_hdr, wh_id, wm_id, ["WAREHOUSE_MANAGER"])
    await assign_roles(pg_client, wm_hdr, wh_id, tech_id, ["MAINTENANCE_TECH"])
    tech_hdr = await login(pg_client, tech_email, pw)

    # 1. Create FORKLIFT asset + assign + conflict on double assign + release
    forklift = (
        await pg_client.post(
            f"/api/v1/warehouses/{wh_id}/assets",
            json={
                "code": f"FL-{suffix}",
                "name": "Forklift 1",
                "asset_type": "FORKLIFT",
                "capacity_kg": "2500",
            },
            headers=wm_hdr,
        )
    ).json()
    asset_id = forklift["id"]

    assert (
        await pg_client.post(
            f"/api/v1/warehouses/{wh_id}/assets/{asset_id}/assign",
            json={"user_id": tech_id},
            headers=wm_hdr,
        )
    ).status_code == 201
    assert (
        await pg_client.post(
            f"/api/v1/warehouses/{wh_id}/assets/{asset_id}/assign",
            json={"user_id": wm_id},
            headers=wm_hdr,
        )
    ).status_code == 409
    assert (
        await pg_client.post(
            f"/api/v1/warehouses/{wh_id}/assets/{asset_id}/release",
            headers=tech_hdr,
        )
    ).status_code == 200

    # 2. Seed spare part stock
    prod = (
        await pg_client.post(
            "/api/v1/products",
            json={"sku": f"PART-{suffix}", "name": "Hydraulic Filter", "base_uom": "PCS"},
            headers=wm_hdr,
        )
    ).json()
    loc = (
        await pg_client.post(
            f"/api/v1/warehouses/{wh_id}/locations",
            json={"code": "PARTS-01", "location_type": "STORAGE"},
            headers=wm_hdr,
        )
    ).json()
    adj = (
        await pg_client.post(
            f"/api/v1/warehouses/{wh_id}/adjustments",
            json={
                "reason_code": "FOUND",
                "approval_required": False,
                "lines": [{"location_id": loc["id"], "product_id": prod["id"], "qty_delta": "10"}],
            },
            headers=wm_hdr,
        )
    ).json()
    await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/adjustments/{adj['id']}/submit", headers=wm_hdr
    )

    # 3. Preventive Maintenance Plan + idempotent generate-due
    plan_resp = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/maintenance-plans",
        json={
            "asset_id": asset_id,
            "title": "30-day Forklift Inspection",
            "interval_days": 30,
            "lead_days": 7,
            "next_due_date": str(date.today()),
        },
        headers=wm_hdr,
    )
    assert plan_resp.status_code == 201
    gen1 = (
        await pg_client.post(
            f"/api/v1/warehouses/{wh_id}/maintenance-plans/generate-due", headers=wm_hdr
        )
    ).json()
    assert gen1["created_count"] == 1
    mo_id = gen1["created_order_ids"][0]

    gen2 = (
        await pg_client.post(
            f"/api/v1/warehouses/{wh_id}/maintenance-plans/generate-due", headers=wm_hdr
        )
    ).json()
    assert gen2["created_count"] == 0

    # 4. Assign -> Start -> Add spare part -> Complete -> SD4 Verify & Close
    assert (
        await pg_client.post(
            f"/api/v1/warehouses/{wh_id}/maintenance-orders/{mo_id}/assign",
            json={"assigned_to": tech_id},
            headers=wm_hdr,
        )
    ).status_code == 200
    assert (
        await pg_client.post(
            f"/api/v1/warehouses/{wh_id}/maintenance-orders/{mo_id}/start",
            headers=tech_hdr,
        )
    ).status_code == 200
    assert (
        await pg_client.get(f"/api/v1/warehouses/{wh_id}/assets/{asset_id}", headers=wm_hdr)
    ).json()["status"] == "IN_MAINTENANCE"

    part_resp = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/maintenance-orders/{mo_id}/parts",
        json={
            "product_id": prod["id"],
            "location_id": loc["id"],
            "description": "Replaced hydraulic filter",
            "qty": "2",
            "unit_cost": "45.50",
        },
        headers=tech_hdr,
    )
    assert part_resp.status_code == 201

    assert (
        await pg_client.post(
            f"/api/v1/warehouses/{wh_id}/maintenance-orders/{mo_id}/complete",
            json={"resolution_note": "Filter replaced and tested"},
            headers=tech_hdr,
        )
    ).status_code == 200

    # SD4: tech cannot verify own work
    assert (
        await pg_client.post(
            f"/api/v1/warehouses/{wh_id}/maintenance-orders/{mo_id}/verify",
            json={"approve": True},
            headers=tech_hdr,
        )
    ).status_code == 403

    closed_mo = (
        await pg_client.post(
            f"/api/v1/warehouses/{wh_id}/maintenance-orders/{mo_id}/verify",
            json={"approve": True, "note": "Verified"},
            headers=wm_hdr,
        )
    ).json()
    assert closed_mo["status"] == "CLOSED"
    assert (
        await pg_client.get(f"/api/v1/warehouses/{wh_id}/assets/{asset_id}", headers=wm_hdr)
    ).json()["status"] == "AVAILABLE"

    plans = (
        await pg_client.get(f"/api/v1/warehouses/{wh_id}/maintenance-plans", headers=wm_hdr)
    ).json()["items"]
    assert plans[0]["last_completed_on"] == str(date.today())

    # 5. Downtime report + integrity check
    dt_report = (
        await pg_client.get(
            f"/api/v1/warehouses/{wh_id}/reports/maintenance-downtime", headers=wm_hdr
        )
    ).json()
    assert len(dt_report) == 1
    assert dt_report[0]["order_count"] == 1
    assert float(dt_report[0]["total_parts_cost"]) == 91.0

    await assert_integrity_healthy(pg_client, wh_id, wm_hdr)
