from httpx import AsyncClient


async def login(ac: AsyncClient, email: str, password: str) -> dict[str, str]:
    r = await ac.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def create_warehouse(
    ac: AsyncClient,
    headers: dict[str, str],
    code: str,
    name: str,
    *,
    allows_self_assignment: bool = True,
    timezone: str = "UTC",
) -> int:
    r = await ac.post(
        "/api/v1/warehouses",
        headers=headers,
        json={
            "code": code,
            "name": name,
            "timezone": timezone,
            "allows_self_assignment": allows_self_assignment,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def assign_roles(
    ac: AsyncClient,
    headers: dict[str, str],
    wh_id: int,
    user_id: int,
    roles: list[str],
) -> None:
    r = await ac.put(
        f"/api/v1/warehouses/{wh_id}/members/{user_id}/roles",
        headers=headers,
        json={"roles": roles},
    )
    assert r.status_code == 200, r.text


async def assert_integrity_healthy(
    ac: AsyncClient, wh_id: int, headers: dict[str, str]
) -> None:
    r = await ac.get(f"/api/v1/warehouses/{wh_id}/inventory/integrity-check", headers=headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["is_healthy"] is True, data
    assert data["balance_vs_ledger_mismatches"] == []
    assert data["reservation_vs_tasks_mismatches"] == []
    assert data["unbalanced_move_txns"] == []
    assert data["so_line_counter_mismatches"] == []


async def seed_warehouse_with_stock(
    ac: AsyncClient, admin_hdr: dict[str, str], op_id: int, suffix: str, qty: str
) -> dict[str, int]:
    wh_id = await create_warehouse(ac, admin_hdr, f"M7-{suffix}", f"M7 WH {suffix}")
    admin_me = (await ac.get("/api/v1/auth/me", headers=admin_hdr)).json()["id"]
    await assign_roles(ac, admin_hdr, wh_id, admin_me, ["WAREHOUSE_MANAGER"])
    await assign_roles(ac, admin_hdr, wh_id, op_id, ["OPERATOR", "INVENTORY_CONTROLLER"])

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
