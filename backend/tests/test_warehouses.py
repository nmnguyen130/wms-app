from httpx import AsyncClient


async def test_warehouse_crud_and_locations(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    # 1. Create warehouse
    resp = await client.post(
        "/api/v1/warehouses",
        json={
            "code": "WH-HCM-01",
            "name": "Ho Chi Minh DC",
            "address": "Zone 9, High-Tech Park, District 9, HCMC",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 201
    wh = resp.json()
    assert wh["code"] == "WH-HCM-01"
    wh_id = wh["id"]

    # 2. List warehouses
    resp = await client.get("/api/v1/warehouses", headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["total"] >= 1

    # 3. Create locations in warehouse
    # 3a. Receiving location
    resp = await client.post(
        f"/api/v1/warehouses/{wh_id}/locations",
        json={
            "code": "LOC-RCV-01",
            "zone_type": "RECEIVING",
            "aisle": "A1",
            "rack": "R1",
            "shelf": "S1",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 201
    rcv_loc = resp.json()
    assert rcv_loc["zone_type"] == "RECEIVING"

    # 3b. Storage location
    resp = await client.post(
        f"/api/v1/warehouses/{wh_id}/locations",
        json={
            "code": "LOC-STR-01",
            "zone_type": "STORAGE",
            "aisle": "A1",
            "rack": "R2",
            "shelf": "S1",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 201

    # 3c. Picking location
    resp = await client.post(
        f"/api/v1/warehouses/{wh_id}/locations",
        json={
            "code": "LOC-PCK-01",
            "zone_type": "PICKING",
            "aisle": "A2",
            "rack": "R1",
            "shelf": "S1",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 201

    # 3d. Staging location
    resp = await client.post(
        f"/api/v1/warehouses/{wh_id}/locations",
        json={
            "code": "LOC-STG-01",
            "zone_type": "STAGING",
            "aisle": "A3",
            "rack": "R1",
            "shelf": "S1",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 201

    # 4. List locations
    resp = await client.get(f"/api/v1/warehouses/{wh_id}/locations", headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["total"] == 4
