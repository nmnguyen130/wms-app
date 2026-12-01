from httpx import AsyncClient


async def test_wave_and_batch_picking(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    # 1. Setup WH, Picking Location, Customer, Product, Stock
    wh = (
        await client.post(
            "/api/v1/warehouses",
            json={"code": "WH-WAVE-01", "name": "Wave DC"},
            headers=admin_headers,
        )
    ).json()

    pck_loc = (
        await client.post(
            f"/api/v1/warehouses/{wh['id']}/locations",
            json={"code": "WAVE-PCK", "zone_type": "PICKING"},
            headers=admin_headers,
        )
    ).json()

    customer = (
        await client.post(
            "/api/v1/partners",
            json={"code": "WAVE-CUS-01", "name": "Wave Customer", "roles": ["CUSTOMER"]},
            headers=admin_headers,
        )
    ).json()

    prod_a = (
        await client.post(
            "/api/v1/products",
            json={"sku": "WAVE-SKU-A", "name": "Item Alpha", "unit_price": "10.00"},
            headers=admin_headers,
        )
    ).json()

    prod_b = (
        await client.post(
            "/api/v1/products",
            json={"sku": "WAVE-SKU-B", "name": "Item Beta", "unit_price": "15.00"},
            headers=admin_headers,
        )
    ).json()

    # Stock items
    for p in (prod_a, prod_b):
        await client.post(
            "/api/v1/inventory/adjustments",
            json={
                "warehouse_id": wh["id"],
                "location_id": pck_loc["id"],
                "product_id": p["id"],
                "qty_delta": "200.00",
                "reason": "Stock for wave picking",
            },
            headers=admin_headers,
        )

    # 2. Create 2 separate Sales Orders
    so1 = (
        await client.post(
            "/api/v1/outbound/sales-orders",
            json={
                "customer_id": customer["id"],
                "warehouse_id": wh["id"],
                "lines": [
                    {"product_id": prod_a["id"], "ordered_qty": "5.00", "unit_price": "10.00"},
                    {"product_id": prod_b["id"], "ordered_qty": "3.00", "unit_price": "15.00"},
                ],
            },
            headers=admin_headers,
        )
    ).json()

    so2 = (
        await client.post(
            "/api/v1/outbound/sales-orders",
            json={
                "customer_id": customer["id"],
                "warehouse_id": wh["id"],
                "lines": [
                    {"product_id": prod_a["id"], "ordered_qty": "10.00", "unit_price": "10.00"},
                    {"product_id": prod_b["id"], "ordered_qty": "7.00", "unit_price": "15.00"},
                ],
            },
            headers=admin_headers,
        )
    ).json()

    # 3. Create Wave grouping both orders
    wave_resp = await client.post(
        "/api/v1/outbound/waves",
        json={
            "warehouse_id": wh["id"],
            "carrier": "DHL Express",
            "destination_zone": "Zone-North",
            "sales_order_ids": [so1["id"], so2["id"]],
        },
        headers=admin_headers,
    )
    assert wave_resp.status_code == 201
    wave = wave_resp.json()
    assert wave["status"] == "PLANNING"

    # 4. Release Wave -> Consolidates lines into a BatchPickTask
    rel_resp = await client.post(
        f"/api/v1/outbound/waves/{wave['id']}/release",
        headers=admin_headers,
    )
    assert rel_resp.status_code == 200
    rel_wave = rel_resp.json()
    assert rel_wave["status"] == "RELEASED"
    assert len(rel_wave["batch_pick_tasks"]) == 1
    batch_task = rel_wave["batch_pick_tasks"][0]
    assert batch_task["status"] == "ASSIGNED"
    # Should have 2 consolidated lines (one for prod_a sum=15, one for prod_b sum=10)
    assert len(batch_task["lines"]) == 2

    # 5. Complete Batch Pick
    b_lines_confirm = [
        {"batch_pick_line_id": line["id"], "picked_qty": line["total_requested_qty"]}
        for line in batch_task["lines"]
    ]
    comp_resp = await client.post(
        f"/api/v1/outbound/batch-picks/{batch_task['id']}/complete",
        json={"lines": b_lines_confirm},
        headers=admin_headers,
    )
    assert comp_resp.status_code == 200
    assert comp_resp.json()["status"] == "COMPLETED"

    # 6. Verify Wave is COMPLETED and individual SOs are now PICKED
    wave_after = (await client.get(f"/api/v1/outbound/waves/{wave['id']}", headers=admin_headers)).json()
    assert wave_after["status"] == "COMPLETED"

    so1_after = (await client.get(f"/api/v1/outbound/sales-orders/{so1['id']}", headers=admin_headers)).json()
    assert so1_after["status"] == "PICKED"

    so2_after = (await client.get(f"/api/v1/outbound/sales-orders/{so2['id']}", headers=admin_headers)).json()
    assert so2_after["status"] == "PICKED"


async def test_cross_docking_flow(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    # 1. Setup WH, Locations (Receiving, Staging), Supplier, Customer, Product
    wh = (
        await client.post(
            "/api/v1/warehouses",
            json={"code": "WH-XDOCK-01", "name": "Cross-Dock Facility"},
            headers=admin_headers,
        )
    ).json()

    rcv_loc = (
        await client.post(
            f"/api/v1/warehouses/{wh['id']}/locations",
            json={"code": "XDOCK-RCV", "zone_type": "RECEIVING"},
            headers=admin_headers,
        )
    ).json()

    stg_loc = (
        await client.post(
            f"/api/v1/warehouses/{wh['id']}/locations",
            json={"code": "XDOCK-STG", "zone_type": "STAGING"},
            headers=admin_headers,
        )
    ).json()

    supplier = (
        await client.post(
            "/api/v1/partners",
            json={"code": "XDOCK-SUP", "name": "Fast Supply Co", "roles": ["SUPPLIER"]},
            headers=admin_headers,
        )
    ).json()

    customer = (
        await client.post(
            "/api/v1/partners",
            json={"code": "XDOCK-CUS", "name": "Urgent Customer", "roles": ["CUSTOMER"]},
            headers=admin_headers,
        )
    ).json()

    product = (
        await client.post(
            "/api/v1/products",
            json={"sku": "XDOCK-SKU-01", "name": "High Demand Widget", "unit_price": "100.00"},
            headers=admin_headers,
        )
    ).json()

    # 2. Open Sales Order waiting for 20 units (zero stock currently)
    so = (
        await client.post(
            "/api/v1/outbound/sales-orders",
            json={
                "customer_id": customer["id"],
                "warehouse_id": wh["id"],
                "lines": [{"product_id": product["id"], "ordered_qty": "20.00", "unit_price": "100.00"}],
            },
            headers=admin_headers,
        )
    ).json()
    assert so["status"] == "CONFIRMED"

    # 3. Incoming PO of 50 units arrives at receiving dock
    po = (
        await client.post(
            "/api/v1/inbound/purchase-orders",
            json={
                "supplier_id": supplier["id"],
                "warehouse_id": wh["id"],
                "lines": [{"product_id": product["id"], "ordered_qty": "50.00", "unit_price": "80.00"}],
            },
            headers=admin_headers,
        )
    ).json()

    rcv = (
        await client.post(
            "/api/v1/inbound/receipts",
            json={
                "purchase_order_id": po["id"],
                "receiving_location_id": rcv_loc["id"],
                "lines": [{"po_line_id": po["lines"][0]["id"], "received_qty": "50.00"}],
            },
            headers=admin_headers,
        )
    ).json()

    # QC Inspect and complete
    await client.post(
        f"/api/v1/inbound/receipts/{rcv['id']}/inspect",
        json={
            "inspections": [
                {
                    "receipt_line_id": rcv["lines"][0]["id"],
                    "accepted_qty": "50.00",
                    "qc_status": "PASSED",
                }
            ]
        },
        headers=admin_headers,
    )
    comp_rcv = (
        await client.post(f"/api/v1/inbound/receipts/{rcv['id']}/complete", headers=admin_headers)
    ).json()
    assert comp_rcv["status"] == "COMPLETED"

    # 4. Evaluate & Execute Cross-Docking directly to STAGING
    xdock_resp = await client.post(
        "/api/v1/inbound/cross-dock/evaluate",
        json={
            "receipt_id": rcv["id"],
            "staging_location_id": stg_loc["id"],
        },
        headers=admin_headers,
    )
    assert xdock_resp.status_code == 201
    links = xdock_resp.json()
    assert len(links) == 1
    assert float(links[0]["qty"]) == 20.0
    assert links[0]["sales_order_id"] == so["id"]

    # 5. Check stock balances: 20 units at STAGING, 30 units at RECEIVING
    bal_stg = await client.get(
        f"/api/v1/inventory/balances?warehouse_id={wh['id']}&location_id={stg_loc['id']}&product_id={product['id']}",
        headers=admin_headers,
    )
    assert float(bal_stg.json()["items"][0]["on_hand_qty"]) == 20.0

    # Verify SO line is now reserved by 20 units
    so_refreshed = (await client.get(f"/api/v1/outbound/sales-orders/{so['id']}", headers=admin_headers)).json()
    assert float(so_refreshed["lines"][0]["reserved_qty"]) == 20.0


async def test_dynamic_replenishment(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    # 1. Setup WH, Picking & Storage locations, Product
    wh = (
        await client.post(
            "/api/v1/warehouses",
            json={"code": "WH-REPL-01", "name": "Replenishment DC"},
            headers=admin_headers,
        )
    ).json()

    pck_loc = (
        await client.post(
            f"/api/v1/warehouses/{wh['id']}/locations",
            json={"code": "REPL-PCK", "zone_type": "PICKING"},
            headers=admin_headers,
        )
    ).json()

    str_loc = (
        await client.post(
            f"/api/v1/warehouses/{wh['id']}/locations",
            json={"code": "REPL-STR", "zone_type": "STORAGE"},
            headers=admin_headers,
        )
    ).json()

    product = (
        await client.post(
            "/api/v1/products",
            json={"sku": "REPL-SKU-01", "name": "Replenished Good", "unit_price": "20.00"},
            headers=admin_headers,
        )
    ).json()

    # Stock: 10 units at PICKING (low!), 100 units at STORAGE (bulk)
    await client.post(
        "/api/v1/inventory/adjustments",
        json={
            "warehouse_id": wh["id"],
            "location_id": pck_loc["id"],
            "product_id": product["id"],
            "qty_delta": "10.00",
            "reason": "Picking stock",
        },
        headers=admin_headers,
    )
    await client.post(
        "/api/v1/inventory/adjustments",
        json={
            "warehouse_id": wh["id"],
            "location_id": str_loc["id"],
            "product_id": product["id"],
            "qty_delta": "100.00",
            "reason": "Bulk storage stock",
        },
        headers=admin_headers,
    )

    # 2. Create Replenishment Rule (min=30, max=100)
    rule_resp = await client.post(
        "/api/v1/inventory/replenishment/rules",
        json={
            "warehouse_id": wh["id"],
            "picking_location_id": pck_loc["id"],
            "product_id": product["id"],
            "min_qty": "30.00",
            "max_qty": "100.00",
        },
        headers=admin_headers,
    )
    assert rule_resp.status_code == 201

    # 3. Trigger Replenishment Scan -> generates task for 90 units (100 - 10)
    scan_resp = await client.post(
        f"/api/v1/inventory/replenishment/scan?warehouse_id={wh['id']}",
        headers=admin_headers,
    )
    assert scan_resp.status_code == 200
    tasks = scan_resp.json()
    assert len(tasks) == 1
    task = tasks[0]
    assert task["status"] == "PENDING"
    assert float(task["qty_to_replenish"]) == 90.0

    # 4. Complete Replenishment Task
    comp_resp = await client.post(
        f"/api/v1/inventory/replenishment/tasks/{task['id']}/complete",
        headers=admin_headers,
    )
    assert comp_resp.status_code == 200
    assert comp_resp.json()["status"] == "COMPLETED"

    # Verify stock at PICKING is now 100
    bal_pck = await client.get(
        f"/api/v1/inventory/balances?warehouse_id={wh['id']}&location_id={pck_loc['id']}&product_id={product['id']}",
        headers=admin_headers,
    )
    assert float(bal_pck.json()["items"][0]["on_hand_qty"]) == 100.0


async def test_stock_transport_order_inter_warehouse(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    # 1. Setup WH A and WH B
    wh_a = (
        await client.post(
            "/api/v1/warehouses",
            json={"code": "WH-STO-A", "name": "Central Hub"},
            headers=admin_headers,
        )
    ).json()

    wh_b = (
        await client.post(
            "/api/v1/warehouses",
            json={"code": "WH-STO-B", "name": "Branch Warehouse"},
            headers=admin_headers,
        )
    ).json()

    loc_a = (
        await client.post(
            f"/api/v1/warehouses/{wh_a['id']}/locations",
            json={"code": "HUB-LOC", "zone_type": "STORAGE"},
            headers=admin_headers,
        )
    ).json()

    loc_b = (
        await client.post(
            f"/api/v1/warehouses/{wh_b['id']}/locations",
            json={"code": "BR-LOC", "zone_type": "STORAGE"},
            headers=admin_headers,
        )
    ).json()

    product = (
        await client.post(
            "/api/v1/products",
            json={"sku": "STO-SKU-01", "name": "Transfer Widget", "unit_price": "45.00"},
            headers=admin_headers,
        )
    ).json()

    # Stock 100 units in Warehouse A
    await client.post(
        "/api/v1/inventory/adjustments",
        json={
            "warehouse_id": wh_a["id"],
            "location_id": loc_a["id"],
            "product_id": product["id"],
            "qty_delta": "100.00",
            "reason": "Stock for inter-warehouse STO",
        },
        headers=admin_headers,
    )

    # 2. Create STO from WH A to WH B for 40 units
    sto_resp = await client.post(
        "/api/v1/inventory/stos",
        json={
            "source_warehouse_id": wh_a["id"],
            "destination_warehouse_id": wh_b["id"],
            "lines": [{"product_id": product["id"], "qty": "40.00"}],
        },
        headers=admin_headers,
    )
    assert sto_resp.status_code == 201
    sto = sto_resp.json()
    assert sto["status"] == "DRAFT"

    # 3. Dispatch STO -> moves to IN_TRANSIT
    disp_resp = await client.post(
        f"/api/v1/inventory/stos/{sto['id']}/dispatch",
        json={"carrier": "Inter-Facility Shuttle", "tracking_number": "TRK-STO-001"},
        headers=admin_headers,
    )
    assert disp_resp.status_code == 200
    assert disp_resp.json()["status"] == "IN_TRANSIT"

    # WH A stock should be reduced to 60
    bal_a = await client.get(
        f"/api/v1/inventory/balances?warehouse_id={wh_a['id']}&product_id={product['id']}",
        headers=admin_headers,
    )
    assert float(bal_a.json()["items"][0]["on_hand_qty"]) == 60.0

    # 4. Receive STO at Warehouse B destination location
    rcv_resp = await client.post(
        f"/api/v1/inventory/stos/{sto['id']}/receive",
        json={"destination_location_id": loc_b["id"]},
        headers=admin_headers,
    )
    assert rcv_resp.status_code == 200
    assert rcv_resp.json()["status"] == "RECEIVED"

    # WH B stock should now be 40
    bal_b = await client.get(
        f"/api/v1/inventory/balances?warehouse_id={wh_b['id']}&product_id={product['id']}",
        headers=admin_headers,
    )
    assert float(bal_b.json()["items"][0]["on_hand_qty"]) == 40.0


async def test_kitting_and_bom(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    # 1. Setup WH, Location, Products (1 Kit + 2 Components)
    wh = (
        await client.post(
            "/api/v1/warehouses",
            json={"code": "WH-KIT-01", "name": "Assembly DC"},
            headers=admin_headers,
        )
    ).json()

    loc = (
        await client.post(
            f"/api/v1/warehouses/{wh['id']}/locations",
            json={"code": "KIT-LOC", "zone_type": "STORAGE"},
            headers=admin_headers,
        )
    ).json()

    comp1 = (
        await client.post(
            "/api/v1/products",
            json={"sku": "COMP-CPU", "name": "CPU Chipset", "unit_price": "200.00"},
            headers=admin_headers,
        )
    ).json()

    comp2 = (
        await client.post(
            "/api/v1/products",
            json={"sku": "COMP-RAM", "name": "16GB RAM Stick", "unit_price": "50.00"},
            headers=admin_headers,
        )
    ).json()

    kit_prod = (
        await client.post(
            "/api/v1/products",
            json={"sku": "KIT-PC-01", "name": "Custom Gaming PC Bundle", "unit_price": "500.00"},
            headers=admin_headers,
        )
    ).json()

    # Stock 10 CPUs and 20 RAMs
    await client.post(
        "/api/v1/inventory/adjustments",
        json={
            "warehouse_id": wh["id"],
            "location_id": loc["id"],
            "product_id": comp1["id"],
            "qty_delta": "10.00",
            "reason": "Component 1 stock",
        },
        headers=admin_headers,
    )
    await client.post(
        "/api/v1/inventory/adjustments",
        json={
            "warehouse_id": wh["id"],
            "location_id": loc["id"],
            "product_id": comp2["id"],
            "qty_delta": "20.00",
            "reason": "Component 2 stock",
        },
        headers=admin_headers,
    )

    # 2. Create BOM (1 Kit = 1 CPU + 2 RAM)
    bom_resp = await client.post(
        "/api/v1/inventory/boms",
        json={
            "parent_product_id": kit_prod["id"],
            "bom_code": "BOM-GAMING-01",
            "components": [
                {"component_product_id": comp1["id"], "quantity": "1.00"},
                {"component_product_id": comp2["id"], "quantity": "2.00"},
            ],
        },
        headers=admin_headers,
    )
    assert bom_resp.status_code == 201
    bom = bom_resp.json()

    # 3. Build 5 Kits -> consumes 5 CPUs & 10 RAMs, produces 5 Kits
    build_resp = await client.post(
        f"/api/v1/inventory/boms/{bom['id']}/build",
        json={
            "warehouse_id": wh["id"],
            "location_id": loc["id"],
            "quantity": "5.00",
        },
        headers=admin_headers,
    )
    assert build_resp.status_code == 200

    # Verify kit stock is 5
    bal_kit = await client.get(
        f"/api/v1/inventory/balances?warehouse_id={wh['id']}&product_id={kit_prod['id']}",
        headers=admin_headers,
    )
    assert float(bal_kit.json()["items"][0]["on_hand_qty"]) == 5.0

    # Verify remaining component stock: CPU=5 (10-5), RAM=10 (20-10)
    bal_c1 = await client.get(
        f"/api/v1/inventory/balances?warehouse_id={wh['id']}&product_id={comp1['id']}",
        headers=admin_headers,
    )
    assert float(bal_c1.json()["items"][0]["on_hand_qty"]) == 5.0

    bal_c2 = await client.get(
        f"/api/v1/inventory/balances?warehouse_id={wh['id']}&product_id={comp2['id']}",
        headers=admin_headers,
    )
    assert float(bal_c2.json()["items"][0]["on_hand_qty"]) == 10.0

    # 4. Disassemble 2 Kits -> reduces Kits by 2, restores 2 CPUs and 4 RAMs
    dis_resp = await client.post(
        f"/api/v1/inventory/boms/{bom['id']}/disassemble",
        json={
            "warehouse_id": wh["id"],
            "location_id": loc["id"],
            "quantity": "2.00",
        },
        headers=admin_headers,
    )
    assert dis_resp.status_code == 200

    bal_kit_after = await client.get(
        f"/api/v1/inventory/balances?warehouse_id={wh['id']}&product_id={kit_prod['id']}",
        headers=admin_headers,
    )
    assert float(bal_kit_after.json()["items"][0]["on_hand_qty"]) == 3.0
