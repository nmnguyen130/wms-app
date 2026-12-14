from collections.abc import AsyncGenerator
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.database import get_db
from app.main import create_app
from app.modules.auth.models import User
from app.modules.auth.service import resolve_principal
from app.security.passwords import hash_password


def _load_env_db_url() -> str:
    env_map: dict[str, str] = {}
    env_path = Path(__file__).resolve().parents[1] / ".env"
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


_engine = create_async_engine(_load_env_db_url(), pool_pre_ping=True)
_session_factory = async_sessionmaker(
    _engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
)


async def _ensure_user(
    email: str, password: str, full_name: str, *, is_system_admin: bool = False
) -> int:
    async with _session_factory() as db:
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


@pytest.mark.asyncio
async def test_phase3_assets_plans_maintenance_and_downtime() -> None:
    suffix = uuid4().hex[:8].upper()
    pw = "StrongPass123!"
    wm_email = f"p3-wm-{suffix}@example.com"
    tech_email = f"p3-tech-{suffix}@example.com"
    wm_id = await _ensure_user(wm_email, pw, "P3 Manager", is_system_admin=True)
    tech_id = await _ensure_user(tech_email, pw, "P3 Tech", is_system_admin=False)

    app = create_app(principal_resolver=resolve_principal)

    async def _override_get_db() -> AsyncGenerator[AsyncSession]:
        async with _session_factory() as session:
            try:
                yield session
                if session.in_transaction():
                    await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        wm_tok = (
            await ac.post("/api/v1/auth/login", json={"email": wm_email, "password": pw})
        ).json()["access_token"]
        wm_hdr = {"Authorization": f"Bearer {wm_tok}"}

        wh_id = (
            await ac.post(
                "/api/v1/warehouses",
                json={"code": f"P3-{suffix}", "name": "Phase 3 WH"},
                headers=wm_hdr,
            )
        ).json()["id"]
        r_wm = await ac.put(
            f"/api/v1/warehouses/{wh_id}/members/{wm_id}/roles",
            json={"roles": ["WAREHOUSE_MANAGER"]},
            headers=wm_hdr,
        )
        assert r_wm.status_code == 200, r_wm.text
        r_tech = await ac.put(
            f"/api/v1/warehouses/{wh_id}/members/{tech_id}/roles",
            json={"roles": ["MAINTENANCE_TECH"]},
            headers=wm_hdr,
        )
        assert r_tech.status_code == 200, r_tech.text
        tech_tok = (
            await ac.post("/api/v1/auth/login", json={"email": tech_email, "password": pw})
        ).json()["access_token"]
        tech_hdr = {"Authorization": f"Bearer {tech_tok}"}

        # 1. Create FORKLIFT asset + assign + conflict on double assign + release
        forklift = (
            await ac.post(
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
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/assets/{asset_id}/assign",
                json={"user_id": tech_id},
                headers=wm_hdr,
            )
        ).status_code == 201
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/assets/{asset_id}/assign",
                json={"user_id": wm_id},
                headers=wm_hdr,
            )
        ).status_code == 409
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/assets/{asset_id}/release",
                headers=tech_hdr,
            )
        ).status_code == 200

        # 2. Seed spare part stock
        prod = (
            await ac.post(
                "/api/v1/products",
                json={"sku": f"PART-{suffix}", "name": "Hydraulic Filter", "base_uom": "PCS"},
                headers=wm_hdr,
            )
        ).json()
        loc = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/locations",
                json={"code": "PARTS-01", "location_type": "STORAGE"},
                headers=wm_hdr,
            )
        ).json()
        adj = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/adjustments",
                json={
                    "reason_code": "FOUND",
                    "approval_required": False,
                    "lines": [
                        {"location_id": loc["id"], "product_id": prod["id"], "qty_delta": "10"}
                    ],
                },
                headers=wm_hdr,
            )
        ).json()
        await ac.post(f"/api/v1/warehouses/{wh_id}/adjustments/{adj['id']}/submit", headers=wm_hdr)

        # 3. Preventive Maintenance Plan + idempotent generate-due
        plan_resp = await ac.post(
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
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/maintenance-plans/generate-due", headers=wm_hdr
            )
        ).json()
        assert gen1["created_count"] == 1
        mo_id = gen1["created_order_ids"][0]

        gen2 = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/maintenance-plans/generate-due", headers=wm_hdr
            )
        ).json()
        assert gen2["created_count"] == 0  # idempotent

        # 4. Assign -> Start -> Add stock spare part -> Complete -> SD4 Verify (rework & close)
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/maintenance-orders/{mo_id}/assign",
                json={"assigned_to": tech_id},
                headers=wm_hdr,
            )
        ).status_code == 200
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/maintenance-orders/{mo_id}/start",
                headers=tech_hdr,
            )
        ).status_code == 200
        assert (
            await ac.get(f"/api/v1/warehouses/{wh_id}/assets/{asset_id}", headers=wm_hdr)
        ).json()["status"] == "IN_MAINTENANCE"

        part_resp = await ac.post(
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
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/maintenance-orders/{mo_id}/complete",
                json={"resolution_note": "Filter replaced and tested"},
                headers=tech_hdr,
            )
        ).status_code == 200

        # SD4: tech cannot verify own work
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/maintenance-orders/{mo_id}/verify",
                json={"approve": True},
                headers=tech_hdr,
            )
        ).status_code == 403

        # WM verifies & closes -> asset returns AVAILABLE & plan advances
        closed_mo = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/maintenance-orders/{mo_id}/verify",
                json={"approve": True, "note": "Verified"},
                headers=wm_hdr,
            )
        ).json()
        assert closed_mo["status"] == "CLOSED"
        assert (
            await ac.get(f"/api/v1/warehouses/{wh_id}/assets/{asset_id}", headers=wm_hdr)
        ).json()["status"] == "AVAILABLE"

        plans = (
            await ac.get(f"/api/v1/warehouses/{wh_id}/maintenance-plans", headers=wm_hdr)
        ).json()["items"]
        assert plans[0]["last_completed_on"] == str(date.today())

        # 5. Downtime report + integrity check
        dt_report = (
            await ac.get(f"/api/v1/warehouses/{wh_id}/reports/maintenance-downtime", headers=wm_hdr)
        ).json()
        assert len(dt_report) == 1
        assert dt_report[0]["order_count"] == 1
        assert float(dt_report[0]["total_parts_cost"]) == 91.0

        integrity = (
            await ac.get(f"/api/v1/warehouses/{wh_id}/inventory/integrity-check", headers=wm_hdr)
        ).json()
        assert integrity["is_healthy"] is True
