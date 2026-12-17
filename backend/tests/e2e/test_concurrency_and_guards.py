import asyncio
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.api import (
    assert_integrity_healthy,
    assign_roles,
    login,
    seed_warehouse_with_stock,
)
from tests.support.db import ensure_user


async def test_parallel_work_order_self_claim_skip_locked(
    pg_client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    suffix = uuid4().hex[:8].upper()
    pw = "StrongPass123!"
    adm_email = f"m7adm1-{suffix}@example.com"
    op_email = f"m7op1-{suffix}@example.com"
    await ensure_user(pg_session_factory, adm_email, pw, "M7 Admin", is_system_admin=True)
    op_id = await ensure_user(pg_session_factory, op_email, pw, "M7 Op")

    admin_hdr = await login(pg_client, adm_email, pw)
    op_hdr = await login(pg_client, op_email, pw)
    env = await seed_warehouse_with_stock(pg_client, admin_hdr, op_id, suffix, "50")
    wh_id = env["wh_id"]

    for _ in range(5):
        r = await pg_client.post(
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
            pg_client.post(f"/api/v1/warehouses/{wh_id}/work-orders/claim", headers=op_hdr)
            for _ in range(8)
        ]
    )
    ok = [r for r in responses if r.status_code == 200]
    not_found = [r for r in responses if r.status_code == 404]
    assert len(ok) == 5, [r.status_code for r in responses]
    assert len(not_found) == 3
    assert len({r.json()["id"] for r in ok}) == 5

    await assert_integrity_healthy(pg_client, wh_id, admin_hdr)


async def test_parallel_fefo_allocation_no_oversell(
    pg_client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    suffix = uuid4().hex[:8].upper()
    pw = "StrongPass123!"
    adm_email = f"m7adm2-{suffix}@example.com"
    await ensure_user(pg_session_factory, adm_email, pw, "M7 Admin", is_system_admin=True)
    op_id = await ensure_user(pg_session_factory, f"m7op2-{suffix}@example.com", pw, "M7 Op")

    admin_hdr = await login(pg_client, adm_email, pw)
    env = await seed_warehouse_with_stock(pg_client, admin_hdr, op_id, suffix, "10")
    wh_id = env["wh_id"]

    cus_id = (
        await pg_client.post(
            "/api/v1/partners",
            headers=admin_hdr,
            json={"code": f"CUS-{suffix}", "name": "Cust", "is_customer": True},
        )
    ).json()["id"]

    so_ids: list[int] = []
    for _ in range(4):
        r = await pg_client.post(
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
            pg_client.post(
                f"/api/v1/warehouses/{wh_id}/sales-orders/{so_id}/confirm",
                headers=admin_hdr,
            )
            for so_id in so_ids
        ]
    )
    assert all(r.status_code == 200 for r in results), [(r.status_code, r.text) for r in results]

    total_reserved = sum(Decimal(r.json()["lines"][0]["reserved_qty"]) for r in results)
    assert total_reserved == Decimal("10")

    bal_r = await pg_client.get(
        f"/api/v1/warehouses/{wh_id}/inventory/balances",
        headers=admin_hdr,
        params={"product_id": env["prod_id"]},
    )
    assert Decimal(bal_r.json()["items"][0]["reserved_qty"]) == Decimal("10")

    await assert_integrity_healthy(pg_client, wh_id, admin_hdr)


async def test_parallel_task_complete_and_shipment_dispatch_idempotent(
    pg_client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    suffix = uuid4().hex[:8].upper()
    pw = "StrongPass123!"
    adm_email = f"m7adm3-{suffix}@example.com"
    op_email = f"m7op3-{suffix}@example.com"
    await ensure_user(pg_session_factory, adm_email, pw, "M7 Admin", is_system_admin=True)
    op_id = await ensure_user(pg_session_factory, op_email, pw, "M7 Op")

    admin_hdr = await login(pg_client, adm_email, pw)
    op_hdr = await login(pg_client, op_email, pw)
    env = await seed_warehouse_with_stock(pg_client, admin_hdr, op_id, suffix, "10")
    wh_id = env["wh_id"]

    cus_id = (
        await pg_client.post(
            "/api/v1/partners",
            headers=admin_hdr,
            json={"code": f"CUS3-{suffix}", "name": "Cust3", "is_customer": True},
        )
    ).json()["id"]
    car_id = (
        await pg_client.post(
            "/api/v1/partners",
            headers=admin_hdr,
            json={"code": f"CAR3-{suffix}", "name": "Car3", "is_carrier": True},
        )
    ).json()["id"]

    so_r = await pg_client.post(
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
    await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/sales-orders/{so_id}/confirm", headers=admin_hdr
    )

    pick_wo_id = (
        await pg_client.get(
            f"/api/v1/warehouses/{wh_id}/work-orders",
            headers=admin_hdr,
            params={"work_type": "PICK"},
        )
    ).json()["items"][0]["id"]
    pick_task_id = (
        await pg_client.get(f"/api/v1/warehouses/{wh_id}/work-orders/{pick_wo_id}", headers=op_hdr)
    ).json()["tasks"][0]["id"]

    # 5 concurrent task completions -> exactly 1 succeeds, 4 get 409
    task_resps = await asyncio.gather(
        *[
            pg_client.post(
                f"/api/v1/warehouses/{wh_id}/work-tasks/{pick_task_id}/complete",
                headers=op_hdr,
                json={"actual_qty": "4", "actual_to_location_id": env["stg_id"]},
            )
            for _ in range(5)
        ]
    )
    assert sorted(r.status_code for r in task_resps) == [200, 409, 409, 409, 409]

    shp_id = (
        await pg_client.post(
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
        await pg_client.post(
            f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/packages",
            headers=op_hdr,
            json={"package_type": "CARTON"},
        )
    ).json()["id"]
    await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/packages/{pkg_id}/items",
        headers=op_hdr,
        json={"sales_order_line_id": so_line_id, "qty": "4"},
    )
    await pg_client.post(f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/pack", headers=op_hdr)

    # 4 concurrent dispatches -> exactly 1 succeeds, 3 get 409
    disp_resps = await asyncio.gather(
        *[
            pg_client.post(
                f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/dispatch",
                headers=op_hdr,
            )
            for _ in range(4)
        ]
    )
    assert sorted(r.status_code for r in disp_resps) == [200, 409, 409, 409]

    await assert_integrity_healthy(pg_client, wh_id, admin_hdr)


async def test_parallel_adjustment_approve_and_sod_rbac(
    pg_client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    suffix = uuid4().hex[:8].upper()
    pw = "StrongPass123!"
    wm1_email = f"wm1-{suffix}@example.com"
    wm2_email = f"wm2-{suffix}@example.com"
    wm3_email = f"wm3-{suffix}@example.com"
    sup_email = f"sup-{suffix}@example.com"
    op_sup_email = f"opsup-{suffix}@example.com"
    viewer_email = f"view-{suffix}@example.com"

    await ensure_user(pg_session_factory, wm1_email, pw, "WM1", is_system_admin=True)
    wm2_id = await ensure_user(pg_session_factory, wm2_email, pw, "WM2")
    wm3_id = await ensure_user(pg_session_factory, wm3_email, pw, "WM3")
    sup_id = await ensure_user(pg_session_factory, sup_email, pw, "Sup")
    op_sup_id = await ensure_user(pg_session_factory, op_sup_email, pw, "OpSup")
    viewer_id = await ensure_user(pg_session_factory, viewer_email, pw, "Viewer")

    wm1_hdr = await login(pg_client, wm1_email, pw)
    wm2_hdr = await login(pg_client, wm2_email, pw)
    wm3_hdr = await login(pg_client, wm3_email, pw)
    sup_hdr = await login(pg_client, sup_email, pw)
    op_sup_hdr = await login(pg_client, op_sup_email, pw)
    viewer_hdr = await login(pg_client, viewer_email, pw)

    env = await seed_warehouse_with_stock(pg_client, wm1_hdr, op_sup_id, suffix, "20")
    wh_id = env["wh_id"]

    for uid, roles in (
        (wm2_id, ["WAREHOUSE_MANAGER"]),
        (wm3_id, ["WAREHOUSE_MANAGER"]),
        (sup_id, ["SUPERVISOR"]),
        (op_sup_id, ["OPERATOR", "SUPERVISOR"]),
        (viewer_id, ["VIEWER"]),
    ):
        await assign_roles(pg_client, wm1_hdr, wh_id, uid, roles)

    # SD2: creator WM1 cannot approve own adjustment
    adj_id = (
        await pg_client.post(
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
    await pg_client.post(f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/submit", headers=wm1_hdr)

    self_approve = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/approve", headers=wm1_hdr
    )
    assert self_approve.status_code == 403

    # Two other WMs concurrently approve -> exactly 1 succeeds, 1 gets 409
    app_resps = await asyncio.gather(
        pg_client.post(f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/approve", headers=wm2_hdr),
        pg_client.post(f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/approve", headers=wm3_hdr),
    )
    assert sorted(r.status_code for r in app_resps) == [200, 409]

    # SD6: pure SUPERVISOR cannot self-assign MOVE work order
    move_wo_id = (
        await pg_client.post(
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
    sd6_r = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/work-orders/{move_wo_id}/assign",
        headers=sup_hdr,
        json={"assigned_to": sup_id, "reason": "self"},
    )
    assert sd6_r.status_code in (400, 403)

    # SD1: op_sup executes task short -> PENDING_REVIEW -> op_sup cannot review -> sup reviews
    move_detail = (
        await pg_client.get(f"/api/v1/warehouses/{wh_id}/work-orders/{move_wo_id}", headers=wm1_hdr)
    ).json()
    task_id = move_detail["tasks"][0]["id"]
    short_r = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/work-tasks/{task_id}/complete",
        headers=op_sup_hdr,
        json={"actual_qty": "3", "actual_to_location_id": env["bin_b"]},
    )
    assert short_r.status_code == 200

    self_rev = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/work-orders/{move_wo_id}/review",
        headers=op_sup_hdr,
        json={"approve": True},
    )
    assert self_rev.status_code == 403

    ok_rev = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/work-orders/{move_wo_id}/review",
        headers=sup_hdr,
        json={"approve": True},
    )
    assert ok_rev.status_code == 200
    assert ok_rev.json()["status"] == "COMPLETED"

    # RBAC: VIEWER denied write
    view_deny = await pg_client.post(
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

    await assert_integrity_healthy(pg_client, wh_id, wm1_hdr)


async def test_postgres_trigger_guards(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with pg_session_factory() as db:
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
