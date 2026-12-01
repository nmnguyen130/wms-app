from httpx import AsyncClient

from app.core.permissions import Role
from tests.conftest import UserFactory


async def _setup_warehouse_and_product(client: AsyncClient, admin_headers: dict[str, str]):
    # Warehouse
    resp = await client.post(
        "/api/v1/warehouses",
        json={"code": "WH-INV-01", "name": "Inventory Test WH"},
        headers=admin_headers,
    )
    wh = resp.json()

    # Locations
    resp_l1 = await client.post(
        f"/api/v1/warehouses/{wh['id']}/locations",
        json={"code": "INV-LOC-01", "zone_type": "STORAGE"},
        headers=admin_headers,
    )
    loc1 = resp_l1.json()

    resp_l2 = await client.post(
        f"/api/v1/warehouses/{wh['id']}/locations",
        json={"code": "INV-LOC-02", "zone_type": "PICKING"},
        headers=admin_headers,
    )
    loc2 = resp_l2.json()

    # Product
    resp_p = await client.post(
        "/api/v1/products",
        json={"sku": "INV-SKU-001", "name": "Inventory Item 1", "unit_price": "50.00"},
        headers=admin_headers,
    )
    prod = resp_p.json()

    return wh, loc1, loc2, prod


async def test_stock_adjust_and_transfer(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    wh, loc1, loc2, prod = await _setup_warehouse_and_product(client, admin_headers)

    # 1. Adjust in (initial on-hand stock)
    adj_resp = await client.post(
        "/api/v1/inventory/adjustments",
        json={
            "warehouse_id": wh["id"],
            "location_id": loc1["id"],
            "product_id": prod["id"],
            "qty_delta": "100.00",
            "reason": "Initial stock intake",
        },
        headers=admin_headers,
    )
    assert adj_resp.status_code == 201
    assert float(adj_resp.json()["qty_change"]) == 100.0

    # 2. Check stock balance
    bal_resp = await client.get(
        f"/api/v1/inventory/balances?warehouse_id={wh['id']}&product_id={prod['id']}",
        headers=admin_headers,
    )
    assert bal_resp.status_code == 200
    bals = bal_resp.json()["items"]
    assert len(bals) == 1
    assert float(bals[0]["on_hand_qty"]) == 100.0
    assert float(bals[0]["available_qty"]) == 100.0

    # 3. Transfer 30 units from LOC-01 to LOC-02
    xfer_resp = await client.post(
        "/api/v1/inventory/transfers",
        json={
            "warehouse_id": wh["id"],
            "from_location_id": loc1["id"],
            "to_location_id": loc2["id"],
            "product_id": prod["id"],
            "qty": "30.00",
            "reason": "Move to picking area",
        },
        headers=admin_headers,
    )
    assert xfer_resp.status_code == 201

    # 4. Verify balances at both locations
    bal_resp2 = await client.get(
        f"/api/v1/inventory/balances?warehouse_id={wh['id']}&product_id={prod['id']}",
        headers=admin_headers,
    )
    bals2 = {b["location_id"]: float(b["on_hand_qty"]) for b in bal_resp2.json()["items"]}
    assert bals2[loc1["id"]] == 70.0
    assert bals2[loc2["id"]] == 30.0


async def test_cycle_counting_flow(
    client: AsyncClient,
    admin_headers: dict[str, str],
    user_factory: UserFactory,
) -> None:
    wh, loc1, _, prod = await _setup_warehouse_and_product(client, admin_headers)

    # Create clerk assigned to warehouse
    await user_factory("clerk@example.com", "Clerk-Passw0rd!123", Role.INVENTORY_CLERK, warehouse_ids=[wh["id"]])
    clerk_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "clerk@example.com", "password": "Clerk-Passw0rd!123"},
    )
    clerk_headers = {"Authorization": f"Bearer {clerk_login.json()['access_token']}"}

    # Put 50 units
    await client.post(
        "/api/v1/inventory/adjustments",
        json={
            "warehouse_id": wh["id"],
            "location_id": loc1["id"],
            "product_id": prod["id"],
            "qty_delta": "50.00",
            "reason": "Initial stock for cycle count",
        },
        headers=admin_headers,
    )

    # 1. Create Cycle Count
    cc_resp = await client.post(
        "/api/v1/inventory/cycle-counts",
        json={
            "warehouse_id": wh["id"],
            "location_id": loc1["id"],
        },
        headers=admin_headers,
    )
    assert cc_resp.status_code == 201
    cc = cc_resp.json()
    assert cc["status"] == "OPEN"
    item_id = cc["items"][0]["id"]

    # 2. Submit count as clerk (found 48 units instead of 50 -> discrepancy -2)
    sub_resp = await client.post(
        f"/api/v1/inventory/cycle-counts/{cc['id']}/submit",
        json={
            "entries": [
                {
                    "item_id": item_id,
                    "counted_qty": "48.00",
                }
            ]
        },
        headers=clerk_headers,
    )
    assert sub_resp.status_code == 200
    assert sub_resp.json()["status"] == "COUNTED"

    # 3. Approve count as admin (Satisfies Separation of Duties)
    app_resp = await client.post(
        f"/api/v1/inventory/cycle-counts/{cc['id']}/approve",
        headers=admin_headers,
    )
    assert app_resp.status_code == 200
    assert app_resp.json()["status"] == "APPROVED"

    # 4. Verify balance is now 48
    bal_resp = await client.get(
        f"/api/v1/inventory/balances?warehouse_id={wh['id']}&product_id={prod['id']}",
        headers=admin_headers,
    )
    assert float(bal_resp.json()["items"][0]["on_hand_qty"]) == 48.0
