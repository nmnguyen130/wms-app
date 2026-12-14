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
async def test_phase2_replenish_cycle_count_returns_trips_and_reports() -> None:
    suffix = uuid4().hex[:8].upper()
    pw = "StrongPass123!"
    wm_email = f"p2-wm-{suffix}@example.com"
    op_email = f"p2-op-{suffix}@example.com"
    wm_id = await _ensure_user(wm_email, pw, "P2 Manager", is_system_admin=True)
    op_id = await _ensure_user(op_email, pw, "P2 Operator", is_system_admin=False)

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
                json={"code": f"P2-{suffix}", "name": "Phase 2 WH", "allows_self_assignment": True},
                headers=wm_hdr,
            )
        ).json()["id"]
        r_wm = await ac.put(
            f"/api/v1/warehouses/{wh_id}/members/{wm_id}/roles",
            json={"roles": ["WAREHOUSE_MANAGER", "SUPERVISOR", "PROCUREMENT", "SALES", "OPERATOR"]},
            headers=wm_hdr,
        )
        assert r_wm.status_code == 200, r_wm.text
        r_op = await ac.put(
            f"/api/v1/warehouses/{wh_id}/members/{op_id}/roles",
            json={"roles": ["OPERATOR", "QC_INSPECTOR", "INVENTORY_CONTROLLER", "DRIVER"]},
            headers=wm_hdr,
        )
        assert r_op.status_code == 200, r_op.text

        op_tok = (
            await ac.post("/api/v1/auth/login", json={"email": op_email, "password": pw})
        ).json()["access_token"]
        op_hdr = {"Authorization": f"Bearer {op_tok}"}

        # Master data
        prod = (
            await ac.post(
                "/api/v1/products",
                json={"sku": f"P2-SKU-{suffix}", "name": "P2 Widget", "base_uom": "PCS"},
                headers=wm_hdr,
            )
        ).json()
        prod_id = prod["id"]
        supp_id = (
            await ac.post(
                "/api/v1/partners",
                json={"code": f"P2-SUP-{suffix}", "name": "P2 Supp", "is_supplier": True},
                headers=wm_hdr,
            )
        ).json()["id"]
        cust_id = (
            await ac.post(
                "/api/v1/partners",
                json={"code": f"P2-CUS-{suffix}", "name": "P2 Cust", "is_customer": True},
                headers=wm_hdr,
            )
        ).json()["id"]

        # Locations: reserve STORAGE (non-pickable), pick face PICKING, STAGING, RETURNS
        reserve_loc = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/locations",
                json={"code": "RES-01", "location_type": "STORAGE", "is_pickable": False},
                headers=wm_hdr,
            )
        ).json()["id"]
        pick_loc = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/locations",
                json={
                    "code": "PCK-01",
                    "location_type": "PICKING",
                    "is_pickable": True,
                    "pick_sequence": 1,
                },
                headers=wm_hdr,
            )
        ).json()["id"]
        stg_loc = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/locations",
                json={"code": "STG-01", "location_type": "STAGING"},
                headers=wm_hdr,
            )
        ).json()["id"]
        ret_loc = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/locations",
                json={"code": "RET-01", "location_type": "RETURNS"},
                headers=wm_hdr,
            )
        ).json()["id"]

        # Seed stock in RES-01 via no-approval adjustment
        adj_id = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/adjustments",
                json={
                    "reason_code": "FOUND",
                    "approval_required": False,
                    "lines": [
                        {"location_id": reserve_loc, "product_id": prod_id, "qty_delta": "50"}
                    ],
                },
                headers=wm_hdr,
            )
        ).json()["id"]
        assert (
            await ac.post(f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/submit", headers=wm_hdr)
        ).status_code == 200

        # 1. Replenishment rule + evaluate + run + execute
        rule_resp = await ac.post(
            f"/api/v1/warehouses/{wh_id}/replenishment-rules",
            json={
                "location_id": pick_loc,
                "product_id": prod_id,
                "min_qty": "5",
                "target_qty": "20",
            },
            headers=op_hdr,
        )
        assert rule_resp.status_code == 201
        eval_resp = await ac.post(
            f"/api/v1/warehouses/{wh_id}/replenishment/evaluate", headers=op_hdr
        )
        assert eval_resp.status_code == 200
        assert len(eval_resp.json()) == 1

        run_resp = await ac.post(f"/api/v1/warehouses/{wh_id}/replenishment/run", headers=wm_hdr)
        assert run_resp.status_code == 200
        rep_wo_id = run_resp.json()["work_order_id"]
        assert rep_wo_id is not None

        rep_wo = (
            await ac.get(f"/api/v1/warehouses/{wh_id}/work-orders/{rep_wo_id}", headers=op_hdr)
        ).json()
        for t in rep_wo["tasks"]:
            assert (
                await ac.post(
                    f"/api/v1/warehouses/{wh_id}/work-tasks/{t['id']}/complete",
                    json={"actual_qty": t["expected_qty"], "actual_to_location_id": pick_loc},
                    headers=op_hdr,
                )
            ).status_code == 200

        # 2. Cycle count with blind mask + allocation lock + SD5 + live-delta adjustment
        cc = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/cycle-counts",
                json={"count_type": "CYCLE", "blind_count": True, "location_ids": [pick_loc]},
                headers=op_hdr,
            )
        ).json()
        cc_id = cc["id"]
        started = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/cycle-counts/{cc_id}/start",
                json={"location_ids": [pick_loc]},
                headers=op_hdr,
            )
        ).json()
        assert started["status"] == "COUNTING"
        assert started["lines"][0]["system_qty"] is None  # blind mask for op
        line_id = started["lines"][0]["id"]

        # Verify SO allocation is blocked while cycle count is open on pick_loc
        so = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/sales-orders",
                json={
                    "customer_id": cust_id,
                    "ship_to_address": "123 Test St",
                    "lines": [{"product_id": prod_id, "ordered_qty": "5"}],
                },
                headers=wm_hdr,
            )
        ).json()
        conf_so = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/sales-orders/{so['id']}/confirm", headers=wm_hdr
            )
        ).json()
        assert conf_so["status"] == "CONFIRMED"  # not ALLOCATED because pick_loc is count-locked

        # Record variance (18 instead of 20)
        rec = await ac.post(
            f"/api/v1/warehouses/{wh_id}/cycle-counts/{cc_id}/lines/{line_id}/record",
            json={"counted_qty": "18"},
            headers=op_hdr,
        )
        assert rec.status_code == 200
        assert rec.json()["status"] == "COUNTED"

        assert (
            await ac.post(f"/api/v1/warehouses/{wh_id}/cycle-counts/{cc_id}/submit", headers=op_hdr)
        ).status_code == 200

        # SD5: counter cannot accept own variance
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/cycle-counts/{cc_id}/lines/{line_id}/accept",
                headers=op_hdr,
            )
        ).status_code == 403

        # WM accepts & completes
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/cycle-counts/{cc_id}/lines/{line_id}/accept",
                headers=wm_hdr,
            )
        ).status_code == 200
        done_cc = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/cycle-counts/{cc_id}/complete",
                headers=wm_hdr,
            )
        ).json()
        assert done_cc["status"] == "COMPLETED"

        # Now SO allocation succeeds!
        alloc_so = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/sales-orders/{so['id']}/allocate", headers=wm_hdr
            )
        ).json()
        assert alloc_so["status"] == "ALLOCATED"

        # 3. Pick, pack, assign to Delivery Trip, depart, fail, and return
        pick_wos = (
            await ac.get(
                f"/api/v1/warehouses/{wh_id}/work-orders",
                params={"sales_order_id": so["id"], "work_type": "PICK"},
                headers=wm_hdr,
            )
        ).json()["items"]
        pick_detail = (
            await ac.get(
                f"/api/v1/warehouses/{wh_id}/work-orders/{pick_wos[0]['id']}", headers=op_hdr
            )
        ).json()
        for t in pick_detail["tasks"]:
            assert (
                await ac.post(
                    f"/api/v1/warehouses/{wh_id}/work-tasks/{t['id']}/complete",
                    json={"actual_qty": t["expected_qty"]},
                    headers=op_hdr,
                )
            ).status_code == 200

        shp = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/shipments",
                json={"sales_order_id": so["id"], "staging_location_id": stg_loc},
                headers=op_hdr,
            )
        ).json()
        pkg = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/shipments/{shp['id']}/packages",
                json={"package_type": "CARTON"},
                headers=op_hdr,
            )
        ).json()
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/shipments/{shp['id']}/packages/{pkg['id']}/items",
            json={"sales_order_line_id": alloc_so["lines"][0]["id"], "qty": "5"},
            headers=op_hdr,
        )
        assert (
            await ac.post(f"/api/v1/warehouses/{wh_id}/shipments/{shp['id']}/pack", headers=op_hdr)
        ).status_code == 200

        # Create VEHICLE asset + Delivery Trip
        van = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/assets",
                json={
                    "code": f"VAN-{suffix}",
                    "name": "Delivery Van 1",
                    "asset_type": "VEHICLE",
                    "license_plate": f"51A-{suffix}",
                },
                headers=wm_hdr,
            )
        ).json()
        trip = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/delivery-trips",
                json={
                    "vehicle_asset_id": van["id"],
                    "driver_user_id": op_id,
                    "planned_date": str(date.today()),
                },
                headers=wm_hdr,
            )
        ).json()
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/delivery-trips/{trip['id']}/shipments",
                json={"shipment_id": shp["id"], "stop_sequence": 1},
                headers=wm_hdr,
            )
        ).status_code == 200
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/delivery-trips/{trip['id']}/start-loading",
                headers=op_hdr,
            )
        ).status_code == 200
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/shipments/{shp['id']}/dispatch", headers=op_hdr
            )
        ).status_code == 200
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/delivery-trips/{trip['id']}/depart", headers=op_hdr
            )
        ).status_code == 200

        # Fail shipment -> auto-create customer return -> complete trip
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/shipments/{shp['id']}/fail",
                json={"failure_reason": "Recipient unavailable"},
                headers=op_hdr,
            )
        ).status_code == 200
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/shipments/{shp['id']}/return",
                json={"return_location_id": ret_loc},
                headers=op_hdr,
            )
        ).status_code == 200
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/delivery-trips/{trip['id']}/complete", headers=op_hdr
            )
        ).status_code == 200

        events = (
            await ac.get(f"/api/v1/warehouses/{wh_id}/shipments/{shp['id']}/events", headers=wm_hdr)
        ).json()
        assert [e["event_type"] for e in events] == [
            "PICKED_UP",
            "OUT_FOR_DELIVERY",
            "DELIVERY_ATTEMPT_FAILED",
        ]

        # 4. Customer Return (auto-created on fail) -> approve (SD3) -> receive -> RESTOCK
        rets = (await ac.get(f"/api/v1/warehouses/{wh_id}/returns", headers=wm_hdr)).json()["items"]
        assert len(rets) == 1
        ret_id = rets[0]["id"]
        assert (
            await ac.post(f"/api/v1/warehouses/{wh_id}/returns/{ret_id}/approve", headers=wm_hdr)
        ).status_code == 200
        ret_detail = (
            await ac.get(f"/api/v1/warehouses/{wh_id}/returns/{ret_id}", headers=wm_hdr)
        ).json()
        ret_line_id = ret_detail["lines"][0]["id"]

        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/returns/{ret_id}/lines/{ret_line_id}/receive",
                json={"qty": "5"},
                headers=op_hdr,
            )
        ).status_code == 200
        disp_resp = await ac.post(
            f"/api/v1/warehouses/{wh_id}/returns/{ret_id}/lines/{ret_line_id}/disposition",
            json={"disposition": "RESTOCK"},
            headers=op_hdr,
        )
        assert disp_resp.status_code == 200
        assert disp_resp.json()["disposition"] == "RESTOCK"

        # 5. Supplier Return: request (op) -> approve (wm, SD3) -> allocate -> pick -> dispatch
        sup_ret = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/returns",
                json={
                    "return_type": "SUPPLIER",
                    "partner_id": supp_id,
                    "reason_code": "DEFECTIVE",
                    "lines": [{"product_id": prod_id, "expected_qty": "2"}],
                },
                headers=wm_hdr,
            )
        ).json()
        # Create another requested by op so wm can approve (SD3)
        sup_ret = await ac.post(
            f"/api/v1/warehouses/{wh_id}/returns",
            json={
                "return_type": "SUPPLIER",
                "partner_id": supp_id,
                "reason_code": "DEFECTIVE",
                "lines": [{"product_id": prod_id, "expected_qty": "2"}],
            },
            headers=op_hdr,
        )
        # OP doesn't have RETURNS_WRITE by default; WM creates and another WM/or test SD3:
        # Grant SALES to op_id so op_id has RETURNS_WRITE and can create return (SD3)
        await ac.put(
            f"/api/v1/warehouses/{wh_id}/members/{op_id}/roles",
            json={"roles": ["OPERATOR", "QC_INSPECTOR", "INVENTORY_CONTROLLER", "DRIVER", "SALES"]},
            headers=wm_hdr,
        )
        op_tok = (
            await ac.post("/api/v1/auth/login", json={"email": op_email, "password": pw})
        ).json()["access_token"]
        op_hdr = {"Authorization": f"Bearer {op_tok}"}
        sup_ret = (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/returns",
                json={
                    "return_type": "SUPPLIER",
                    "partner_id": supp_id,
                    "reason_code": "DEFECTIVE",
                    "lines": [{"product_id": prod_id, "expected_qty": "2"}],
                },
                headers=op_hdr,
            )
        ).json()
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/returns/{sup_ret['id']}/approve", headers=wm_hdr
            )
        ).status_code == 200
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/returns/{sup_ret['id']}/allocate", headers=wm_hdr
            )
        ).status_code == 200

        sup_wos = (
            await ac.get(
                f"/api/v1/warehouses/{wh_id}/work-orders",
                params={"return_order_id": sup_ret["id"], "work_type": "PICK"},
                headers=wm_hdr,
            )
        ).json()["items"]
        sup_wo_detail = (
            await ac.get(
                f"/api/v1/warehouses/{wh_id}/work-orders/{sup_wos[0]['id']}", headers=op_hdr
            )
        ).json()
        for t in sup_wo_detail["tasks"]:
            assert (
                await ac.post(
                    f"/api/v1/warehouses/{wh_id}/work-tasks/{t['id']}/complete",
                    json={"actual_qty": t["expected_qty"]},
                    headers=op_hdr,
                )
            ).status_code == 200
        assert (
            await ac.post(
                f"/api/v1/warehouses/{wh_id}/returns/{sup_ret['id']}/dispatch",
                headers=op_hdr,
            )
        ).status_code == 200

        # 6. Reports + Section 5.6 integrity checks
        assert (
            await ac.get(f"/api/v1/warehouses/{wh_id}/reports/lot-trace", headers=wm_hdr)
        ).status_code == 200
        assert (
            await ac.get(f"/api/v1/warehouses/{wh_id}/reports/work-overdue", headers=wm_hdr)
        ).status_code == 200
        assert (
            await ac.get(f"/api/v1/warehouses/{wh_id}/reports/inventory-aging", headers=wm_hdr)
        ).status_code == 200

        integrity = (
            await ac.get(f"/api/v1/warehouses/{wh_id}/inventory/integrity-check", headers=wm_hdr)
        ).json()
        assert integrity["is_healthy"] is True
        assert integrity["balance_vs_ledger_mismatches"] == []
        assert integrity["reservation_vs_tasks_mismatches"] == []
        assert integrity["unbalanced_move_txns"] == []
        assert integrity["so_line_counter_mismatches"] == []
