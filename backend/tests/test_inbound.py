from httpx import AsyncClient


async def test_inbound_po_receipt_qc_putaway(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    # 1. Setup WH, Locations, Supplier, Product
    wh = (
        await client.post(
            "/api/v1/warehouses",
            json={"code": "WH-INB-01", "name": "Inbound Test WH"},
            headers=admin_headers,
        )
    ).json()

    rcv_loc = (
        await client.post(
            f"/api/v1/warehouses/{wh['id']}/locations",
            json={"code": "INB-RCV", "zone_type": "RECEIVING"},
            headers=admin_headers,
        )
    ).json()

    str_loc = (
        await client.post(
            f"/api/v1/warehouses/{wh['id']}/locations",
            json={"code": "INB-STR", "zone_type": "STORAGE"},
            headers=admin_headers,
        )
    ).json()

    supplier = (
        await client.post(
            "/api/v1/partners",
            json={"code": "INB-SUP-01", "name": "Inbound Supplier", "roles": ["SUPPLIER"]},
            headers=admin_headers,
        )
    ).json()

    product = (
        await client.post(
            "/api/v1/products",
            json={"sku": "INB-PROD-01", "name": "Inbound SKU", "unit_price": "25.00"},
            headers=admin_headers,
        )
    ).json()

    # 2. Create Purchase Order
    po_resp = await client.post(
        "/api/v1/inbound/purchase-orders",
        json={
            "supplier_id": supplier["id"],
            "warehouse_id": wh["id"],
            "lines": [
                {
                    "product_id": product["id"],
                    "ordered_qty": "100.00",
                    "unit_price": "25.00",
                }
            ],
        },
        headers=admin_headers,
    )
    assert po_resp.status_code == 201
    po = po_resp.json()
    assert po["status"] == "ISSUED"
    po_line_id = po["lines"][0]["id"]

    # 3. Create Goods Receipt at Receiving Location
    rcv_resp = await client.post(
        "/api/v1/inbound/receipts",
        json={
            "purchase_order_id": po["id"],
            "receiving_location_id": rcv_loc["id"],
            "note": "Arrived at bay 2",
            "lines": [
                {
                    "po_line_id": po_line_id,
                    "received_qty": "100.00",
                }
            ],
        },
        headers=admin_headers,
    )
    assert rcv_resp.status_code == 201
    receipt = rcv_resp.json()
    assert receipt["status"] == "RECEIVING"
    receipt_line_id = receipt["lines"][0]["id"]

    # 4. Perform QC inspection (all 100 units passed)
    inspect_resp = await client.post(
        f"/api/v1/inbound/receipts/{receipt['id']}/inspect",
        json={
            "inspections": [
                {
                    "receipt_line_id": receipt_line_id,
                    "accepted_qty": "100.00",
                    "rejected_qty": "0.00",
                    "qc_status": "PASSED",
                    "qc_note": "Quality inspection verified 100%",
                }
            ]
        },
        headers=admin_headers,
    )
    assert inspect_resp.status_code == 200
    assert inspect_resp.json()["status"] == "QC_INSPECTED"

    # 5. Complete receipt (generates putaway task)
    comp_resp = await client.post(
        f"/api/v1/inbound/receipts/{receipt['id']}/complete",
        headers=admin_headers,
    )
    assert comp_resp.status_code == 200
    comp_receipt = comp_resp.json()
    assert comp_receipt["status"] == "COMPLETED"
    assert len(comp_receipt["putaway_tasks"]) == 1
    putaway_task = comp_receipt["putaway_tasks"][0]
    assert putaway_task["status"] == "PENDING"

    # 6. Complete Putaway to STORAGE location
    put_resp = await client.post(
        f"/api/v1/inbound/putaway-tasks/{putaway_task['id']}/complete",
        json={"to_location_id": str_loc["id"]},
        headers=admin_headers,
    )
    assert put_resp.status_code == 200
    assert put_resp.json()["status"] == "COMPLETED"

    # 7. Check stock balance at STORAGE location
    bal_resp = await client.get(
        f"/api/v1/inventory/balances?warehouse_id={wh['id']}&location_id={str_loc['id']}&product_id={product['id']}",
        headers=admin_headers,
    )
    assert bal_resp.status_code == 200
    assert float(bal_resp.json()["items"][0]["on_hand_qty"]) == 100.0
