import asyncio
from collections.abc import AsyncGenerator
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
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


_m7_engine = create_async_engine(_load_env_db_url(), pool_pre_ping=True, pool_size=20)
_m7_session_factory = async_sessionmaker(
    _m7_engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
)


def _make_test_app():
    app = create_app(principal_resolver=resolve_principal)

    async def _override_get_db() -> AsyncGenerator[AsyncSession]:
        async with _m7_session_factory() as session:
            try:
                yield session
                if session.in_transaction():
                    await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = _override_get_db
    return app


async def _ensure_user(
    email: str, password: str, full_name: str, *, is_system_admin: bool = False
) -> int:
    async with _m7_session_factory() as db:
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


async def _login(ac: AsyncClient, email: str, password: str) -> dict[str, str]:
    r = await ac.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _assert_integrity_healthy(ac: AsyncClient, wh_id: int, hdr: dict[str, str]) -> None:
    r = await ac.get(f"/api/v1/warehouses/{wh_id}/inventory/integrity-check", headers=hdr)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["is_healthy"] is True, data
    assert data["balance_vs_ledger_mismatches"] == []
    assert data["reservation_vs_tasks_mismatches"] == []
    assert data["unbalanced_move_txns"] == []
    assert data["so_line_counter_mismatches"] == []


async def _seed_warehouse_with_stock(
    ac: AsyncClient, admin_hdr: dict[str, str], op_id: int, suffix: str, qty: str
) -> dict[str, int]:
    r = await ac.post(
        "/api/v1/warehouses",
        headers=admin_hdr,
        json={
            "code": f"M7-{suffix}",
            "name": f"M7 WH {suffix}",
            "timezone": "UTC",
            "allows_self_assignment": True,
        },
    )
    assert r.status_code == 201, r.text
    wh_id = r.json()["id"]

    admin_me = (await ac.get("/api/v1/auth/me", headers=admin_hdr)).json()["id"]
    await ac.put(
        f"/api/v1/warehouses/{wh_id}/members/{admin_me}/roles",
        headers=admin_hdr,
        json={"roles": ["WAREHOUSE_MANAGER"]},
    )
    await ac.put(
        f"/api/v1/warehouses/{wh_id}/members/{op_id}/roles",
        headers=admin_hdr,
        json={"roles": ["OPERATOR", "INVENTORY_CONTROLLER"]},
    )

    prod_id = (
        await ac.post(
            "/api/v1/products",
            headers=admin_hdr,
            json={"sku": f"M7SKU-{suffix}", "name": f"M7 Item {suffix}", "base_uom": "PCS"},
        )
    ).json()["id"]

    bin_a = (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/locations",
            headers=admin_hdr,
            json={
                "code": "BIN-A",
                "location_type": "PICKING",
                "can_store_inventory": True,
                "is_pickable": True,
                "pick_sequence": 1,
            },
        )
    ).json()["id"]
    bin_b = (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/locations",
            headers=admin_hdr,
            json={
                "code": "BIN-B",
                "location_type": "STORAGE",
                "can_store_inventory": True,
            },
        )
    ).json()["id"]
    stg_id = (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/locations",
            headers=admin_hdr,
            json={"code": "STG-1", "location_type": "STAGING", "can_store_inventory": True},
        )
    ).json()["id"]

    adj_r = await ac.post(
        f"/api/v1/warehouses/{wh_id}/adjustments",
        headers=admin_hdr,
        json={
            "reason_code": "FOUND",
            "approval_required": False,
            "lines": [{"location_id": bin_a, "product_id": prod_id, "qty_delta": qty}],
        },
    )
    assert adj_r.status_code == 201, adj_r.text
    adj_id = adj_r.json()["id"]
    sub_r = await ac.post(
        f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/submit", headers=admin_hdr
    )
    assert sub_r.status_code == 200, sub_r.text

    return {
        "wh_id": wh_id,
        "prod_id": prod_id,
        "bin_a": bin_a,
        "bin_b": bin_b,
        "stg_id": stg_id,
    }


@pytest.mark.asyncio
async def test_parallel_work_order_self_claim_skip_locked() -> None:
    suffix = uuid4().hex[:8].upper()
    pw = "StrongPass123!"
    await _ensure_user(f"m7adm1-{suffix}@example.com", pw, "M7 Admin", is_system_admin=True)
    op_id = await _ensure_user(f"m7op1-{suffix}@example.com", pw, "M7 Op")

    app = _make_test_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_hdr = await _login(ac, f"m7adm1-{suffix}@example.com", pw)
        op_hdr = await _login(ac, f"m7op1-{suffix}@example.com", pw)
        env = await _seed_warehouse_with_stock(ac, admin_hdr, op_id, suffix, "50")
        wh_id = env["wh_id"]

        for _ in range(5):
            r = await ac.post(
                f"/api/v1/warehouses/{wh_id}/work-orders/move",
                headers=admin_hdr,
                json={
                    "tasks": [
                        {
                            "source_location_id": env["bin_a"],
                            "to_location_id": env["bin_b"],
                            "product_id": env["prod_id"],
                            "qty": "2",
                        }
                    ]
                },
            )
            assert r.status_code == 201, r.text

        responses = await asyncio.gather(
            *[
                ac.post(f"/api/v1/warehouses/{wh_id}/work-orders/claim", headers=op_hdr)
                for _ in range(8)
            ]
        )
        ok = [r for r in responses if r.status_code == 200]
        not_found = [r for r in responses if r.status_code == 404]
        assert len(ok) == 5, [r.status_code for r in responses]
        assert len(not_found) == 3
        claimed_ids = {r.json()["id"] for r in ok}
        assert len(claimed_ids) == 5

        await _assert_integrity_healthy(ac, wh_id, admin_hdr)


@pytest.mark.asyncio
async def test_parallel_fefo_allocation_no_oversell() -> None:
    suffix = uuid4().hex[:8].upper()
    pw = "StrongPass123!"
    await _ensure_user(f"m7adm2-{suffix}@example.com", pw, "M7 Admin", is_system_admin=True)
    op_id = await _ensure_user(f"m7op2-{suffix}@example.com", pw, "M7 Op")

    app = _make_test_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_hdr = await _login(ac, f"m7adm2-{suffix}@example.com", pw)
        env = await _seed_warehouse_with_stock(ac, admin_hdr, op_id, suffix, "10")
        wh_id = env["wh_id"]

        cus_id = (
            await ac.post(
                "/api/v1/partners",
                headers=admin_hdr,
                json={"code": f"CUS-{suffix}", "name": "Cust", "is_customer": True},
            )
        ).json()["id"]

        so_ids: list[int] = []
        for _ in range(4):
            r = await ac.post(
                f"/api/v1/warehouses/{wh_id}/sales-orders",
                headers=admin_hdr,
                json={
                    "customer_id": cus_id,
                    "ship_to_address": "100 Main St",
                    "lines": [{"product_id": env["prod_id"], "ordered_qty": "6"}],
                },
            )
            assert r.status_code == 201
            so_ids.append(r.json()["id"])

        results = await asyncio.gather(
            *[
                ac.post(
                    f"/api/v1/warehouses/{wh_id}/sales-orders/{so_id}/confirm",
                    headers=admin_hdr,
                )
                for so_id in so_ids
            ]
        )
        assert all(r.status_code == 200 for r in results), [
            (r.status_code, r.text) for r in results
        ]

        total_reserved = sum(Decimal(r.json()["lines"][0]["reserved_qty"]) for r in results)
        assert total_reserved == Decimal("10")

        bal_r = await ac.get(
            f"/api/v1/warehouses/{wh_id}/inventory/balances",
            headers=admin_hdr,
            params={"product_id": env["prod_id"]},
        )
        assert Decimal(bal_r.json()["items"][0]["reserved_qty"]) == Decimal("10")

        await _assert_integrity_healthy(ac, wh_id, admin_hdr)


@pytest.mark.asyncio
async def test_parallel_task_complete_and_shipment_dispatch_idempotent() -> None:
    suffix = uuid4().hex[:8].upper()
    pw = "StrongPass123!"
    await _ensure_user(f"m7adm3-{suffix}@example.com", pw, "M7 Admin", is_system_admin=True)
    op_id = await _ensure_user(f"m7op3-{suffix}@example.com", pw, "M7 Op")

    app = _make_test_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        admin_hdr = await _login(ac, f"m7adm3-{suffix}@example.com", pw)
        op_hdr = await _login(ac, f"m7op3-{suffix}@example.com", pw)
        env = await _seed_warehouse_with_stock(ac, admin_hdr, op_id, suffix, "10")
        wh_id = env["wh_id"]

        cus_id = (
            await ac.post(
                "/api/v1/partners",
                headers=admin_hdr,
                json={"code": f"CUS3-{suffix}", "name": "Cust3", "is_customer": True},
            )
        ).json()["id"]
        car_id = (
            await ac.post(
                "/api/v1/partners",
                headers=admin_hdr,
                json={"code": f"CAR3-{suffix}", "name": "Car3", "is_carrier": True},
            )
        ).json()["id"]

        so_r = await ac.post(
            f"/api/v1/warehouses/{wh_id}/sales-orders",
            headers=admin_hdr,
            json={
                "customer_id": cus_id,
                "ship_to_address": "200 Main St",
                "lines": [{"product_id": env["prod_id"], "ordered_qty": "4"}],
            },
        )
        so_id = so_r.json()["id"]
        so_line_id = so_r.json()["lines"][0]["id"]
        await ac.post(f"/api/v1/warehouses/{wh_id}/sales-orders/{so_id}/confirm", headers=admin_hdr)

        pick_wo_id = (
            await ac.get(
                f"/api/v1/warehouses/{wh_id}/work-orders",
                headers=admin_hdr,
                params={"work_type": "PICK"},
            )
        ).json()["items"][0]["id"]
        pick_task_id = (
            await ac.get(f"/api/v1/warehouses/{wh_id}/work-orders/{pick_wo_id}", headers=op_hdr)
        ).json()["tasks"][0]["id"]

        # 5 concurrent task completions -> exactly 1 succeeds, 4 get 409
        task_resps = await asyncio.gather(
            *[
                ac.post(
                    f"/api/v1/warehouses/{wh_id}/work-tasks/{pick_task_id}/complete",
                    headers=op_hdr,
                    json={"actual_qty": "4", "actual_to_location_id": env["stg_id"]},
                )
                for _ in range(5)
            ]
        )
        assert sorted(r.status_code for r in task_resps) == [200, 409, 409, 409, 409]

        # Pack and run 4 concurrent dispatches -> exactly 1 succeeds, 3 get 409
        shp_id = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/shipments",
                headers=op_hdr,
                json={
                    "sales_order_id": so_id,
                    "staging_location_id": env["stg_id"],
                    "carrier_id": car_id,
                },
            )
        ).json()["id"]
        pkg_id = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/packages",
                headers=op_hdr,
                json={"package_type": "CARTON"},
            )
        ).json()["id"]
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/packages/{pkg_id}/items",
            headers=op_hdr,
            json={"sales_order_line_id": so_line_id, "qty": "4"},
        )
        await ac.post(f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/pack", headers=op_hdr)

        disp_resps = await asyncio.gather(
            *[
                ac.post(
                    f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/dispatch",
                    headers=op_hdr,
                )
                for _ in range(4)
            ]
        )
        assert sorted(r.status_code for r in disp_resps) == [200, 409, 409, 409]

        await _assert_integrity_healthy(ac, wh_id, admin_hdr)


@pytest.mark.asyncio
async def test_parallel_adjustment_approve_and_sod_rbac() -> None:
    suffix = uuid4().hex[:8].upper()
    pw = "StrongPass123!"
    await _ensure_user(f"wm1-{suffix}@example.com", pw, "WM1", is_system_admin=True)
    wm2_id = await _ensure_user(f"wm2-{suffix}@example.com", pw, "WM2")
    wm3_id = await _ensure_user(f"wm3-{suffix}@example.com", pw, "WM3")
    sup_id = await _ensure_user(f"sup-{suffix}@example.com", pw, "Sup")
    op_sup_id = await _ensure_user(f"opsup-{suffix}@example.com", pw, "OpSup")
    viewer_id = await _ensure_user(f"view-{suffix}@example.com", pw, "Viewer")

    app = _make_test_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        wm1_hdr = await _login(ac, f"wm1-{suffix}@example.com", pw)
        wm2_hdr = await _login(ac, f"wm2-{suffix}@example.com", pw)
        wm3_hdr = await _login(ac, f"wm3-{suffix}@example.com", pw)
        sup_hdr = await _login(ac, f"sup-{suffix}@example.com", pw)
        op_sup_hdr = await _login(ac, f"opsup-{suffix}@example.com", pw)
        viewer_hdr = await _login(ac, f"view-{suffix}@example.com", pw)

        env = await _seed_warehouse_with_stock(ac, wm1_hdr, op_sup_id, suffix, "20")
        wh_id = env["wh_id"]

        for uid, roles in (
            (wm2_id, ["WAREHOUSE_MANAGER"]),
            (wm3_id, ["WAREHOUSE_MANAGER"]),
            (sup_id, ["SUPERVISOR"]),
            (op_sup_id, ["OPERATOR", "SUPERVISOR"]),
            (viewer_id, ["VIEWER"]),
        ):
            r = await ac.put(
                f"/api/v1/warehouses/{wh_id}/members/{uid}/roles",
                headers=wm1_hdr,
                json={"roles": roles},
            )
            assert r.status_code == 200

        # SD2: creator WM1 cannot approve own adjustment
        adj_id = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/adjustments",
                headers=wm1_hdr,
                json={
                    "reason_code": "FOUND",
                    "approval_required": True,
                    "lines": [
                        {
                            "location_id": env["bin_a"],
                            "product_id": env["prod_id"],
                            "qty_delta": "3",
                        }
                    ],
                },
            )
        ).json()["id"]
        await ac.post(f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/submit", headers=wm1_hdr)

        self_approve = await ac.post(
            f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/approve", headers=wm1_hdr
        )
        assert self_approve.status_code == 403

        # Two other WMs concurrently approve -> exactly 1 succeeds, 1 gets 409
        app_resps = await asyncio.gather(
            ac.post(f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/approve", headers=wm2_hdr),
            ac.post(f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/approve", headers=wm3_hdr),
        )
        assert sorted(r.status_code for r in app_resps) == [200, 409]

        # SD6: pure SUPERVISOR cannot self-assign MOVE work order
        move_wo_id = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/work-orders/move",
                headers=wm1_hdr,
                json={
                    "tasks": [
                        {
                            "source_location_id": env["bin_a"],
                            "to_location_id": env["bin_b"],
                            "product_id": env["prod_id"],
                            "qty": "5",
                        }
                    ]
                },
            )
        ).json()["id"]
        sd6_r = await ac.post(
            f"/api/v1/warehouses/{wh_id}/work-orders/{move_wo_id}/assign",
            headers=sup_hdr,
            json={"assigned_to": sup_id, "reason": "self"},
        )
        assert sd6_r.status_code in (400, 403)

        # SD1: op_sup executes task short -> PENDING_REVIEW -> op_sup cannot review -> sup reviews
        move_detail = (
            await ac.get(f"/api/v1/warehouses/{wh_id}/work-orders/{move_wo_id}", headers=wm1_hdr)
        ).json()
        task_id = move_detail["tasks"][0]["id"]
        short_r = await ac.post(
            f"/api/v1/warehouses/{wh_id}/work-tasks/{task_id}/complete",
            headers=op_sup_hdr,
            json={"actual_qty": "3", "actual_to_location_id": env["bin_b"]},
        )
        assert short_r.status_code == 200

        self_rev = await ac.post(
            f"/api/v1/warehouses/{wh_id}/work-orders/{move_wo_id}/review",
            headers=op_sup_hdr,
            json={"approve": True},
        )
        assert self_rev.status_code == 403

        ok_rev = await ac.post(
            f"/api/v1/warehouses/{wh_id}/work-orders/{move_wo_id}/review",
            headers=sup_hdr,
            json={"approve": True},
        )
        assert ok_rev.status_code == 200
        assert ok_rev.json()["status"] == "COMPLETED"

        # RBAC: VIEWER denied write
        view_deny = await ac.post(
            f"/api/v1/warehouses/{wh_id}/work-orders/move",
            headers=viewer_hdr,
            json={
                "tasks": [
                    {
                        "source_location_id": env["bin_a"],
                        "to_location_id": env["bin_b"],
                        "product_id": env["prod_id"],
                        "qty": "1",
                    }
                ]
            },
        )
        assert view_deny.status_code == 403

        await _assert_integrity_healthy(ac, wh_id, wm1_hdr)


@pytest.mark.asyncio
async def test_postgres_trigger_guards() -> None:
    async with _m7_session_factory() as db:
        with pytest.raises(DBAPIError):
            await db.execute(text("UPDATE stock_balances SET on_hand_qty = on_hand_qty + 1"))
        await db.rollback()

        with pytest.raises(DBAPIError):
            await db.execute(text("DELETE FROM audit_logs"))
        await db.rollback()

        with pytest.raises(DBAPIError):
            await db.execute(text("UPDATE stock_ledger SET note = 'tamper'"))
        await db.rollback()

        with pytest.raises(DBAPIError):
            await db.execute(text("DELETE FROM purchase_orders WHERE status <> 'DRAFT'"))
        await db.rollback()
