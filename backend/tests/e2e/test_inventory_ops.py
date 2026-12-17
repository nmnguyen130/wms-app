from datetime import date
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.api import assert_integrity_healthy, assign_roles, create_warehouse, login
from tests.support.db import ensure_user


async def _seed_base_stock(
    ac: AsyncClient, wm_hdr: dict[str, str], wh_id: int, suffix: str
) -> dict[str, int]:
    prod_id = (
        await ac.post(
            "/api/v1/products",
            json={"sku": f"P2-SKU-{suffix}", "name": "P2 Widget", "base_uom": "PCS"},
            headers=wm_hdr,
        )
    ).json()["id"]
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

    adj_id = (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/adjustments",
            json={
                "reason_code": "FOUND",
                "approval_required": False,
                "lines": [{"location_id": reserve_loc, "product_id": prod_id, "qty_delta": "50"}],
            },
            headers=wm_hdr,
        )
    ).json()["id"]
    assert (
        await ac.post(f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/submit", headers=wm_hdr)
    ).status_code == 200

    return {
        "prod_id": prod_id,
        "supp_id": supp_id,
        "cust_id": cust_id,
        "reserve_loc": reserve_loc,
        "pick_loc": pick_loc,
        "stg_loc": stg_loc,
        "ret_loc": ret_loc,
    }


async def _run_replenishment(
    ac: AsyncClient,
    wm_hdr: dict[str, str],
    op_hdr: dict[str, str],
    wh_id: int,
    pick_loc: int,
    prod_id: int,
) -> None:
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


async def _run_cycle_count_and_adjustment(
    ac: AsyncClient,
    wm_hdr: dict[str, str],
    op_hdr: dict[str, str],
    wh_id: int,
    ctx: dict[str, int],
) -> dict:
    cc = (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/cycle-counts",
            json={"count_type": "CYCLE", "blind_count": True, "location_ids": [ctx["pick_loc"]]},
            headers=op_hdr,
        )
    ).json()
    cc_id = cc["id"]
    started = (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/cycle-counts/{cc_id}/start",
            json={"location_ids": [ctx["pick_loc"]]},
            headers=op_hdr,
        )
    ).json()
    assert started["status"] == "COUNTING"
    assert started["lines"][0]["system_qty"] is None
    line_id = started["lines"][0]["id"]

    # SO allocation must block while pick_loc is count-locked
    so = (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/sales-orders",
            json={
                "customer_id": ctx["cust_id"],
                "ship_to_address": "123 Test St",
                "lines": [{"product_id": ctx["prod_id"], "ordered_qty": "5"}],
            },
            headers=wm_hdr,
        )
    ).json()
    conf_so = (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/sales-orders/{so['id']}/confirm", headers=wm_hdr
        )
    ).json()
    assert conf_so["status"] == "CONFIRMED"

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

    assert (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/cycle-counts/{cc_id}/lines/{line_id}/accept",
            headers=wm_hdr,
        )
    ).status_code == 200
    done_cc = (
        await ac.post(f"/api/v1/warehouses/{wh_id}/cycle-counts/{cc_id}/complete", headers=wm_hdr)
    ).json()
    assert done_cc["status"] == "COMPLETED"

    alloc_so = (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/sales-orders/{so['id']}/allocate", headers=wm_hdr
        )
    ).json()
    assert alloc_so["status"] == "ALLOCATED"
    return alloc_so


async def _run_returns_and_trips(
    ac: AsyncClient,
    wm_hdr: dict[str, str],
    op_hdr: dict[str, str],
    wh_id: int,
    op_id: int,
    op_email: str,
    pw: str,
    ctx: dict[str, int],
    alloc_so: dict,
    suffix: str,
) -> None:
    pick_wos = (
        await ac.get(
            f"/api/v1/warehouses/{wh_id}/work-orders",
            params={"sales_order_id": alloc_so["id"], "work_type": "PICK"},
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
            json={"sales_order_id": alloc_so["id"], "staging_location_id": ctx["stg_loc"]},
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
            json={"return_location_id": ctx["ret_loc"]},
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

    # Customer Return (auto-created on fail) -> approve (SD3) -> receive -> RESTOCK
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

    # Supplier Return: grant SALES to op_id so op requests and wm approves (SD3)
    await assign_roles(
        ac,
        wm_hdr,
        wh_id,
        op_id,
        ["OPERATOR", "QC_INSPECTOR", "INVENTORY_CONTROLLER", "DRIVER", "SALES"],
    )
    op_hdr = await login(ac, op_email, pw)
    sup_ret = (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/returns",
            json={
                "return_type": "SUPPLIER",
                "partner_id": ctx["supp_id"],
                "reason_code": "DEFECTIVE",
                "lines": [{"product_id": ctx["prod_id"], "expected_qty": "2"}],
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
            f"/api/v1/warehouses/{wh_id}/returns/{sup_ret['id']}/dispatch", headers=op_hdr
        )
    ).status_code == 200


async def _verify_reports(ac: AsyncClient, wm_hdr: dict[str, str], wh_id: int) -> None:
    assert (
        await ac.get(f"/api/v1/warehouses/{wh_id}/reports/lot-trace", headers=wm_hdr)
    ).status_code == 200
    assert (
        await ac.get(f"/api/v1/warehouses/{wh_id}/reports/work-overdue", headers=wm_hdr)
    ).status_code == 200
    assert (
        await ac.get(f"/api/v1/warehouses/{wh_id}/reports/inventory-aging", headers=wm_hdr)
    ).status_code == 200


async def test_inventory_ops_replenish_cycle_count_returns_trips_and_reports(
    pg_client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    suffix = uuid4().hex[:8].upper()
    pw = "StrongPass123!"
    wm_email = f"p2-wm-{suffix}@example.com"
    op_email = f"p2-op-{suffix}@example.com"
    wm_id = await ensure_user(pg_session_factory, wm_email, pw, "P2 Manager", is_system_admin=True)
    op_id = await ensure_user(pg_session_factory, op_email, pw, "P2 Operator")

    wm_hdr = await login(pg_client, wm_email, pw)
    wh_id = await create_warehouse(pg_client, wm_hdr, f"P2-{suffix}", "Phase 2 WH")
    await assign_roles(
        pg_client,
        wm_hdr,
        wh_id,
        wm_id,
        ["WAREHOUSE_MANAGER", "SUPERVISOR", "PROCUREMENT", "SALES", "OPERATOR"],
    )
    await assign_roles(
        pg_client,
        wm_hdr,
        wh_id,
        op_id,
        ["OPERATOR", "QC_INSPECTOR", "INVENTORY_CONTROLLER", "DRIVER"],
    )
    op_hdr = await login(pg_client, op_email, pw)

    ctx = await _seed_base_stock(pg_client, wm_hdr, wh_id, suffix)
    await _run_replenishment(pg_client, wm_hdr, op_hdr, wh_id, ctx["pick_loc"], ctx["prod_id"])
    alloc_so = await _run_cycle_count_and_adjustment(pg_client, wm_hdr, op_hdr, wh_id, ctx)
    await _run_returns_and_trips(
        pg_client, wm_hdr, op_hdr, wh_id, op_id, op_email, pw, ctx, alloc_so, suffix
    )
    await _verify_reports(pg_client, wm_hdr, wh_id)
    await assert_integrity_healthy(pg_client, wh_id, wm_hdr)
