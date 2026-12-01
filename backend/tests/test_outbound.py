from httpx import AsyncClient


async def test_outbound_so_pick_ship_return_flow(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    # 1. Setup WH, Picking Location, Customer, Product, Stock
    wh = (
        await client.post(
            "/api/v1/warehouses",
            json={"code": "WH-OUT-01", "name": "Outbound Test WH"},
            headers=admin_headers,
        )
    ).json()

    pck_loc = (
        await client.post(
            f"/api/v1/warehouses/{wh['id']}/locations",
            json={"code": "OUT-PCK", "zone_type": "PICKING"},
            headers=admin_headers,
        )
    ).json()

    customer = (
        await client.post(
            "/api/v1/partners",
            json={"code": "OUT-CUS-01", "name": "Outbound Customer", "roles": ["CUSTOMER"]},
            headers=admin_headers,
        )
    ).json()

    product = (
        await client.post(
            "/api/v1/products",
            json={"sku": "OUT-PROD-01", "name": "Outbound SKU", "unit_price": "80.00"},
            headers=admin_headers,
        )
    ).json()

    # Stock 100 units at picking location
    await client.post(
        "/api/v1/inventory/adjustments",
        json={
            "warehouse_id": wh["id"],
            "location_id": pck_loc["id"],
            "product_id": product["id"],
            "qty_delta": "100.00",
            "reason": "Stock for outbound orders",
        },
        headers=admin_headers,
    )

    # 2. Create Sales Order
    so_resp = await client.post(
        "/api/v1/outbound/sales-orders",
        json={
            "customer_id": customer["id"],
            "warehouse_id": wh["id"],
            "lines": [
                {
                    "product_id": product["id"],
                    "ordered_qty": "10.00",
                    "unit_price": "80.00",
                }
            ],
        },
        headers=admin_headers,
    )
    assert so_resp.status_code == 201
    so = so_resp.json()
    assert so["status"] == "CONFIRMED"

    # 3. Allocate Sales Order
    alloc_resp = await client.post(
        f"/api/v1/outbound/sales-orders/{so['id']}/allocate",
        json={},
        headers=admin_headers,
    )
    assert alloc_resp.status_code == 200
    allocated_so = alloc_resp.json()
    assert allocated_so["status"] == "ALLOCATED"
    assert len(allocated_so["pick_tasks"]) == 1
    pt = allocated_so["pick_tasks"][0]
    pt_line_id = pt["lines"][0]["id"]

    # 4. Complete Pick Task
    pt_comp_resp = await client.post(
        f"/api/v1/outbound/pick-tasks/{pt['id']}/complete",
        json={
            "lines": [
                {
                    "pick_line_id": pt_line_id,
                    "picked_qty": "10.00",
                }
            ]
        },
        headers=admin_headers,
    )
    assert pt_comp_resp.status_code == 200
    assert pt_comp_resp.json()["status"] == "COMPLETED"

    # 5. Create Shipment (PACKED)
    shp_resp = await client.post(
        "/api/v1/outbound/shipments",
        json={
            "sales_order_id": so["id"],
            "pick_task_id": pt["id"],
            "carrier": "FedEx Express",
        },
        headers=admin_headers,
    )
    assert shp_resp.status_code == 201
    shp = shp_resp.json()
    assert shp["status"] == "PACKED"

    # 6. Stage Shipment (STAGED)
    stg_resp = await client.post(
        f"/api/v1/outbound/shipments/{shp['id']}/stage",
        headers=admin_headers,
    )
    assert stg_resp.status_code == 200
    assert stg_resp.json()["status"] == "STAGED"

    # 7. Dispatch Shipment (SHIPPED)
    disp_resp = await client.post(
        f"/api/v1/outbound/shipments/{shp['id']}/dispatch",
        headers=admin_headers,
    )
    assert disp_resp.status_code == 200
    assert disp_resp.json()["status"] == "SHIPPED"

    # 8. Return Order (Customer returns 2 units)
    ret_resp = await client.post(
        "/api/v1/outbound/returns",
        json={
            "sales_order_id": so["id"],
            "reason": "Customer ordered excess quantity",
            "lines": [
                {
                    "product_id": product["id"],
                    "qty": "2.00",
                }
            ],
        },
        headers=admin_headers,
    )
    assert ret_resp.status_code == 201
    ret = ret_resp.json()
    ret_line_id = ret["lines"][0]["id"]

    # Process return back to restock at picking location
    proc_resp = await client.post(
        f"/api/v1/outbound/returns/{ret['id']}/process",
        json={
            "decisions": [
                {
                    "return_line_id": ret_line_id,
                    "disposition": "RESTOCK",
                    "target_location_id": pck_loc["id"],
                }
            ]
        },
        headers=admin_headers,
    )
    assert proc_resp.status_code == 200
    assert proc_resp.json()["status"] == "PROCESSED"
