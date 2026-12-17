from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.api import assert_integrity_healthy, assign_roles, create_warehouse, login
from tests.support.db import ensure_user


async def _setup_master_data(
    ac: AsyncClient,
    admin_hdr: dict[str, str],
    op_hdr: dict[str, str],
    wh_id: int,
    suffix: str,
) -> dict[str, int]:
    cat_id = (
        await ac.post(
            "/api/v1/categories",
            headers=admin_hdr,
            json={"code": f"CAT-{suffix}", "name": "Pharma"},
        )
    ).json()["id"]

    r = await ac.post(
        "/api/v1/products",
        headers=admin_hdr,
        json={
            "category_id": cat_id,
            "sku": f"SKU-{suffix}",
            "name": "Vaccine Vial",
            "base_uom": "PCS",
            "base_barcode": f"BC-{suffix}",
            "requires_lot": True,
            "requires_expiry": True,
            "requires_qc": True,
        },
    )
    assert r.status_code == 201, r.text
    prod_id = r.json()["id"]

    r = await ac.get(f"/api/v1/products/by-barcode/BC-{suffix}", headers=op_hdr)
    assert r.status_code == 200
    assert r.json()["product"]["id"] == prod_id

    sup_id = (
        await ac.post(
            "/api/v1/partners",
            headers=admin_hdr,
            json={"code": f"SUP-{suffix}", "name": "Supplier Co", "is_supplier": True},
        )
    ).json()["id"]
    cus_id = (
        await ac.post(
            "/api/v1/partners",
            headers=admin_hdr,
            json={"code": f"CUS-{suffix}", "name": "Customer Co", "is_customer": True},
        )
    ).json()["id"]
    car_id = (
        await ac.post(
            "/api/v1/partners",
            headers=admin_hdr,
            json={"code": f"CAR-{suffix}", "name": "Carrier Co", "is_carrier": True},
        )
    ).json()["id"]

    rcv_loc_id = (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/locations",
            headers=admin_hdr,
            json={"code": "RCV-01", "location_type": "RECEIVING", "can_store_inventory": True},
        )
    ).json()["id"]
    bin_loc_id = (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/locations",
            headers=admin_hdr,
            json={
                "code": "BIN-A1",
                "location_type": "PICKING",
                "can_store_inventory": True,
                "is_pickable": True,
                "pick_sequence": 1,
            },
        )
    ).json()["id"]
    stg_loc_id = (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/locations",
            headers=admin_hdr,
            json={"code": "STG-01", "location_type": "STAGING", "can_store_inventory": True},
        )
    ).json()["id"]

    return {
        "prod_id": prod_id,
        "sup_id": sup_id,
        "cus_id": cus_id,
        "car_id": car_id,
        "rcv_loc_id": rcv_loc_id,
        "bin_loc_id": bin_loc_id,
        "stg_loc_id": stg_loc_id,
    }


async def _receive_qc_putaway(
    ac: AsyncClient,
    admin_hdr: dict[str, str],
    op_hdr: dict[str, str],
    wh_id: int,
    md: dict[str, int],
    suffix: str,
) -> int:
    r = await ac.post(
        f"/api/v1/warehouses/{wh_id}/purchase-orders",
        headers=admin_hdr,
        json={
            "supplier_id": md["sup_id"],
            "lines": [{"product_id": md["prod_id"], "ordered_qty": "10", "unit_price": "5.00"}],
        },
    )
    assert r.status_code == 201, r.text
    po_id = r.json()["id"]
    po_line_id = r.json()["lines"][0]["id"]

    r = await ac.post(
        f"/api/v1/warehouses/{wh_id}/purchase-orders/{po_id}/issue", headers=admin_hdr
    )
    assert r.status_code == 200
    assert r.json()["status"] == "ISSUED"

    r = await ac.post(
        f"/api/v1/warehouses/{wh_id}/receipts",
        headers=op_hdr,
        json={"purchase_order_id": po_id, "receiving_location_id": md["rcv_loc_id"]},
    )
    assert r.status_code == 201, r.text
    rec_id = r.json()["id"]

    r = await ac.post(
        f"/api/v1/warehouses/{wh_id}/receipts/{rec_id}/lines",
        headers=op_hdr,
        json={
            "po_line_id": po_line_id,
            "qty": "10",
            "lot_number": f"LOT-{suffix}",
            "manufactured_date": "2026-01-01",
            "expiry_date": "2027-12-31",
        },
    )
    assert r.status_code == 201, r.text
    rec_line_id = r.json()["id"]
    lot_id = r.json()["lot_id"]
    assert r.json()["qc_status"] == "PENDING"

    r = await ac.post(
        f"/api/v1/warehouses/{wh_id}/receipts/{rec_id}/lines/{rec_line_id}/qc",
        headers=op_hdr,
        json={"accepted_qty": "8", "rejected_qty": "2", "reject_reason": "Damaged vial seal"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["qc_status"] == "PARTIAL"

    r = await ac.post(f"/api/v1/warehouses/{wh_id}/receipts/{rec_id}/close", headers=op_hdr)
    assert r.status_code == 200

    putaway_wo_id = (
        await ac.get(
            f"/api/v1/warehouses/{wh_id}/work-orders",
            headers=admin_hdr,
            params={"work_type": "PUTAWAY"},
        )
    ).json()["items"][0]["id"]
    putaway_task_id = (
        await ac.get(f"/api/v1/warehouses/{wh_id}/work-orders/{putaway_wo_id}", headers=op_hdr)
    ).json()["tasks"][0]["id"]

    r = await ac.post(
        f"/api/v1/warehouses/{wh_id}/work-tasks/{putaway_task_id}/complete",
        headers=op_hdr,
        json={"actual_qty": "8", "actual_to_location_id": md["bin_loc_id"]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "COMPLETED"
    return lot_id


async def _order_allocate_pick_pack_ship(
    ac: AsyncClient,
    admin_hdr: dict[str, str],
    op_hdr: dict[str, str],
    wh_id: int,
    md: dict[str, int],
    lot_id: int,
    suffix: str,
) -> None:
    r = await ac.post(
        f"/api/v1/warehouses/{wh_id}/sales-orders",
        headers=admin_hdr,
        json={
            "customer_id": md["cus_id"],
            "ship_to_name": "Hospital A",
            "ship_to_address": "123 Main St",
            "lines": [{"product_id": md["prod_id"], "ordered_qty": "6", "unit_price": "12.00"}],
        },
    )
    assert r.status_code == 201, r.text
    so_id = r.json()["id"]
    so_line_id = r.json()["lines"][0]["id"]

    r = await ac.post(
        f"/api/v1/warehouses/{wh_id}/sales-orders/{so_id}/confirm", headers=admin_hdr
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ALLOCATED"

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

    r = await ac.post(
        f"/api/v1/warehouses/{wh_id}/work-tasks/{pick_task_id}/complete",
        headers=op_hdr,
        json={"actual_qty": "6", "actual_to_location_id": md["stg_loc_id"]},
    )
    assert r.status_code == 200, r.text

    r = await ac.post(
        f"/api/v1/warehouses/{wh_id}/shipments",
        headers=op_hdr,
        json={"sales_order_id": so_id, "staging_location_id": md["stg_loc_id"]},
    )
    assert r.status_code == 201, r.text
    shp_id = r.json()["id"]

    pkg_id = (
        await ac.post(
            f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/packages",
            headers=op_hdr,
            json={"package_type": "CARTON"},
        )
    ).json()["id"]

    r = await ac.post(
        f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/packages/{pkg_id}/items",
        headers=op_hdr,
        json={"sales_order_line_id": so_line_id, "lot_id": lot_id, "qty": "6"},
    )
    assert r.status_code == 201, r.text

    r = await ac.post(f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/pack", headers=op_hdr)
    assert r.status_code == 200
    assert r.json()["status"] == "PACKED"

    r = await ac.patch(
        f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/carrier",
        headers=admin_hdr,
        json={"carrier_id": md["car_id"], "tracking_number": f"TRK-{suffix}"},
    )
    assert r.status_code == 200

    r = await ac.post(f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/dispatch", headers=op_hdr)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "SHIPPED"

    r = await ac.post(
        f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/deliver",
        headers=op_hdr,
        json={"delivered_to_name": "Receiver X", "pod_ref": "POD-001"},
    )
    assert r.status_code == 200
    assert r.json()["status"] == "DELIVERED"


async def test_inbound_outbound_e2e_lifecycle(
    pg_client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    suffix = uuid4().hex[:8].upper()
    admin_email = f"admin-{suffix}@example.com"
    op_email = f"op-{suffix}@example.com"
    pw = "StrongPass123!"

    admin_id = await ensure_user(
        pg_session_factory, admin_email, pw, "E2E Admin", is_system_admin=True
    )
    op_id = await ensure_user(pg_session_factory, op_email, pw, "E2E Operator")

    # 1. Auth: login + /me + refresh
    r = await pg_client.post("/api/v1/auth/login", json={"email": admin_email, "password": pw})
    assert r.status_code == 200, r.text
    admin_tokens = r.json()
    admin_hdr = {"Authorization": f"Bearer {admin_tokens['access_token']}"}

    r = await pg_client.get("/api/v1/auth/me", headers=admin_hdr)
    assert r.status_code == 200
    assert r.json()["id"] == admin_id

    r = await pg_client.post(
        "/api/v1/auth/refresh", json={"refresh_token": admin_tokens["refresh_token"]}
    )
    assert r.status_code == 200
    admin_hdr = {"Authorization": f"Bearer {r.json()['access_token']}"}

    # 2. Warehouse + roles
    wh_id = await create_warehouse(pg_client, admin_hdr, f"WH-{suffix}", f"Warehouse {suffix}")
    await assign_roles(pg_client, admin_hdr, wh_id, admin_id, ["WAREHOUSE_MANAGER"])
    await assign_roles(
        pg_client,
        admin_hdr,
        wh_id,
        op_id,
        ["OPERATOR", "QC_INSPECTOR", "INVENTORY_CONTROLLER"],
    )
    op_hdr = await login(pg_client, op_email, pw)

    # 3. Master data + Inbound + Adjustment + Outbound + Integrity
    md = await _setup_master_data(pg_client, admin_hdr, op_hdr, wh_id, suffix)
    lot_id = await _receive_qc_putaway(pg_client, admin_hdr, op_hdr, wh_id, md, suffix)

    # 4. Inventory Adjustment + SoD SD2 check
    r = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/adjustments",
        headers=op_hdr,
        json={
            "reason_code": "FOUND",
            "approval_required": True,
            "lines": [
                {
                    "location_id": md["bin_loc_id"],
                    "product_id": md["prod_id"],
                    "lot_id": lot_id,
                    "qty_delta": "2",
                }
            ],
        },
    )
    assert r.status_code == 201, r.text
    adj_id = r.json()["id"]

    r = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/submit", headers=op_hdr
    )
    assert r.status_code == 200
    assert r.json()["status"] == "PENDING_APPROVAL"

    r = await pg_client.post(
        f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/approve", headers=admin_hdr
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "POSTED"

    await _order_allocate_pick_pack_ship(
        pg_client, admin_hdr, op_hdr, wh_id, md, lot_id, suffix
    )
    await assert_integrity_healthy(pg_client, wh_id, admin_hdr)
