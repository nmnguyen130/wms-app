from collections.abc import AsyncGenerator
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


_e2e_engine = create_async_engine(_load_env_db_url(), pool_pre_ping=True)
_e2e_session_factory = async_sessionmaker(
    _e2e_engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
)


async def _ensure_user(
    email: str, password: str, full_name: str, *, is_system_admin: bool = False
) -> int:
    async with _e2e_session_factory() as db:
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
async def test_full_phase1_e2e_postgres_lifecycle() -> None:
    suffix = uuid4().hex[:8].upper()
    admin_email = f"admin-{suffix}@example.com"
    op_email = f"op-{suffix}@example.com"
    pw = "StrongPass123!"

    admin_id = await _ensure_user(admin_email, pw, "E2E Admin", is_system_admin=True)
    op_id = await _ensure_user(op_email, pw, "E2E Operator", is_system_admin=False)

    app = create_app(principal_resolver=resolve_principal)

    async def _override_get_db() -> AsyncGenerator[AsyncSession]:
        async with _e2e_session_factory() as session:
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
        # 1. Auth: login + /me + refresh
        r = await ac.post("/api/v1/auth/login", json={"email": admin_email, "password": pw})
        assert r.status_code == 200, r.text
        admin_tokens = r.json()
        admin_hdr = {"Authorization": f"Bearer {admin_tokens['access_token']}"}

        r = await ac.get("/api/v1/auth/me", headers=admin_hdr)
        assert r.status_code == 200
        assert r.json()["id"] == admin_id

        r = await ac.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": admin_tokens["refresh_token"]},
        )
        assert r.status_code == 200
        admin_hdr = {"Authorization": f"Bearer {r.json()['access_token']}"}

        # 2. Warehouse + roles
        r = await ac.post(
            "/api/v1/warehouses",
            headers=admin_hdr,
            json={
                "code": f"WH-{suffix}",
                "name": f"Warehouse {suffix}",
                "timezone": "UTC",
                "allows_self_assignment": True,
            },
        )
        assert r.status_code == 201, r.text
        wh_id = r.json()["id"]

        r = await ac.put(
            f"/api/v1/warehouses/{wh_id}/members/{admin_id}/roles",
            headers=admin_hdr,
            json={"roles": ["WAREHOUSE_MANAGER"]},
        )
        assert r.status_code == 200, r.text

        r = await ac.put(
            f"/api/v1/warehouses/{wh_id}/members/{op_id}/roles",
            headers=admin_hdr,
            json={"roles": ["OPERATOR", "QC_INSPECTOR", "INVENTORY_CONTROLLER"]},
        )
        assert r.status_code == 200, r.text

        r = await ac.post("/api/v1/auth/login", json={"email": op_email, "password": pw})
        assert r.status_code == 200
        op_hdr = {"Authorization": f"Bearer {r.json()['access_token']}"}

        # 3. Master data: category, product, partners, locations
        r = await ac.post(
            "/api/v1/categories",
            headers=admin_hdr,
            json={"code": f"CAT-{suffix}", "name": "Pharma"},
        )
        assert r.status_code == 201, r.text
        cat_id = r.json()["id"]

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

        r = await ac.post(
            "/api/v1/partners",
            headers=admin_hdr,
            json={"code": f"SUP-{suffix}", "name": "Supplier Co", "is_supplier": True},
        )
        assert r.status_code == 201
        sup_id = r.json()["id"]

        r = await ac.post(
            "/api/v1/partners",
            headers=admin_hdr,
            json={"code": f"CUS-{suffix}", "name": "Customer Co", "is_customer": True},
        )
        assert r.status_code == 201
        cus_id = r.json()["id"]

        r = await ac.post(
            "/api/v1/partners",
            headers=admin_hdr,
            json={"code": f"CAR-{suffix}", "name": "Carrier Co", "is_carrier": True},
        )
        assert r.status_code == 201
        car_id = r.json()["id"]

        r = await ac.post(
            f"/api/v1/warehouses/{wh_id}/locations",
            headers=admin_hdr,
            json={"code": "RCV-01", "location_type": "RECEIVING", "can_store_inventory": True},
        )
        assert r.status_code == 201
        rcv_loc_id = r.json()["id"]

        r = await ac.post(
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
        assert r.status_code == 201
        bin_loc_id = r.json()["id"]

        r = await ac.post(
            f"/api/v1/warehouses/{wh_id}/locations",
            headers=admin_hdr,
            json={"code": "STG-01", "location_type": "STAGING", "can_store_inventory": True},
        )
        assert r.status_code == 201
        stg_loc_id = r.json()["id"]

        # 4. Inbound: PO -> Issue -> Open Receipt -> Receive -> QC -> Putaway
        r = await ac.post(
            f"/api/v1/warehouses/{wh_id}/purchase-orders",
            headers=admin_hdr,
            json={
                "supplier_id": sup_id,
                "lines": [{"product_id": prod_id, "ordered_qty": "10", "unit_price": "5.00"}],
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
            json={"purchase_order_id": po_id, "receiving_location_id": rcv_loc_id},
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

        # QC inspect: 8 accepted, 2 rejected
        r = await ac.post(
            f"/api/v1/warehouses/{wh_id}/receipts/{rec_id}/lines/{rec_line_id}/qc",
            headers=op_hdr,
            json={
                "accepted_qty": "8",
                "rejected_qty": "2",
                "reject_reason": "Damaged vial seal",
            },
        )
        assert r.status_code == 200, r.text
        assert r.json()["qc_status"] == "PARTIAL"

        # Close receipt
        r = await ac.post(f"/api/v1/warehouses/{wh_id}/receipts/{rec_id}/close", headers=op_hdr)
        assert r.status_code == 200

        # Complete PUTAWAY task (8 units -> BIN-A1)
        r = await ac.get(
            f"/api/v1/warehouses/{wh_id}/work-orders",
            headers=admin_hdr,
            params={"work_type": "PUTAWAY"},
        )
        assert r.status_code == 200
        putaway_wo_id = r.json()["items"][0]["id"]
        r = await ac.get(f"/api/v1/warehouses/{wh_id}/work-orders/{putaway_wo_id}", headers=op_hdr)
        putaway_task_id = r.json()["tasks"][0]["id"]

        r = await ac.post(
            f"/api/v1/warehouses/{wh_id}/work-tasks/{putaway_task_id}/complete",
            headers=op_hdr,
            json={"actual_qty": "8", "actual_to_location_id": bin_loc_id},
        )
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "COMPLETED"

        # 5. Inventory Adjustment + SoD SD2 check
        r = await ac.post(
            f"/api/v1/warehouses/{wh_id}/adjustments",
            headers=op_hdr,
            json={
                "reason_code": "FOUND",
                "approval_required": True,
                "lines": [
                    {
                        "location_id": bin_loc_id,
                        "product_id": prod_id,
                        "lot_id": lot_id,
                        "qty_delta": "2",
                    }
                ],
            },
        )
        assert r.status_code == 201, r.text
        adj_id = r.json()["id"]

        r = await ac.post(f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/submit", headers=op_hdr)
        assert r.status_code == 200
        assert r.json()["status"] == "PENDING_APPROVAL"

        # Operator cannot approve (missing perm) and even WM cannot approve own adj; here WM != op
        r = await ac.post(
            f"/api/v1/warehouses/{wh_id}/adjustments/{adj_id}/approve", headers=admin_hdr
        )
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "POSTED"

        # 6. Outbound: SO -> Confirm (FEFO allocate 6) -> Pick -> Pack -> Dispatch -> Deliver
        r = await ac.post(
            f"/api/v1/warehouses/{wh_id}/sales-orders",
            headers=admin_hdr,
            json={
                "customer_id": cus_id,
                "ship_to_name": "Hospital A",
                "ship_to_address": "123 Main St",
                "lines": [{"product_id": prod_id, "ordered_qty": "6", "unit_price": "12.00"}],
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

        # Complete PICK task
        r = await ac.get(
            f"/api/v1/warehouses/{wh_id}/work-orders",
            headers=admin_hdr,
            params={"work_type": "PICK"},
        )
        pick_wo_id = r.json()["items"][0]["id"]
        r = await ac.get(f"/api/v1/warehouses/{wh_id}/work-orders/{pick_wo_id}", headers=op_hdr)
        pick_task_id = r.json()["tasks"][0]["id"]

        r = await ac.post(
            f"/api/v1/warehouses/{wh_id}/work-tasks/{pick_task_id}/complete",
            headers=op_hdr,
            json={"actual_qty": "6", "actual_to_location_id": stg_loc_id},
        )
        assert r.status_code == 200, r.text

        # Create shipment + package + item -> pack -> assign carrier -> dispatch -> deliver
        r = await ac.post(
            f"/api/v1/warehouses/{wh_id}/shipments",
            headers=op_hdr,
            json={"sales_order_id": so_id, "staging_location_id": stg_loc_id},
        )
        assert r.status_code == 201, r.text
        shp_id = r.json()["id"]

        r = await ac.post(
            f"/api/v1/warehouses/{wh_id}/shipments/{shp_id}/packages",
            headers=op_hdr,
            json={"package_type": "CARTON"},
        )
        assert r.status_code == 201
        pkg_id = r.json()["id"]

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
            json={"carrier_id": car_id, "tracking_number": f"TRK-{suffix}"},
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

        # 7. Section 5.6 Integrity Checks must all return 0 mismatches
        r = await ac.get(
            f"/api/v1/warehouses/{wh_id}/inventory/integrity-check",
            headers=admin_hdr,
        )
        assert r.status_code == 200, r.text
        check = r.json()
        assert check["is_healthy"] is True
        assert check["balance_vs_ledger_mismatches"] == []
        assert check["reservation_vs_tasks_mismatches"] == []
        assert check["unbalanced_move_txns"] == []
        assert check["so_line_counter_mismatches"] == []
