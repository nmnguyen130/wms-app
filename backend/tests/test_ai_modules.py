import uuid
from httpx import AsyncClient


async def test_ai_slotting_and_copilot(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    # 1. Setup WH, Location, Products
    wh = (
        await client.post(
            "/api/v1/warehouses",
            json={"code": "WH-AI-01", "name": "AI Test Facility"},
            headers=admin_headers,
        )
    ).json()

    loc = (
        await client.post(
            f"/api/v1/warehouses/{wh['id']}/locations",
            json={"code": "AI-LOC-01", "zone_type": "STORAGE"},
            headers=admin_headers,
        )
    ).json()

    prod_fast = (
        await client.post(
            "/api/v1/products",
            json={"sku": "AI-FAST-01", "name": "Fast Mover Item", "unit_price": "100.00"},
            headers=admin_headers,
        )
    ).json()

    prod_slow = (
        await client.post(
            "/api/v1/products",
            json={"sku": "AI-SLOW-01", "name": "Slow Mover Item", "unit_price": "20.00"},
            headers=admin_headers,
        )
    ).json()

    # Stock items
    for p in (prod_fast, prod_slow):
        await client.post(
            "/api/v1/inventory/adjustments",
            json={
                "warehouse_id": wh["id"],
                "location_id": loc["id"],
                "product_id": p["id"],
                "qty_delta": "500.00",
                "reason": "Stock for AI testing",
            },
            headers=admin_headers,
        )

    # 2. Test Smart Slotting Recommendations
    slot_resp = await client.get(
        f"/api/v1/ai/slotting/{wh['id']}?days=30",
        headers=admin_headers,
    )
    assert slot_resp.status_code == 200
    slotting = slot_resp.json()
    assert slotting["warehouse_id"] == wh["id"]
    assert slotting["total_products_analyzed"] >= 2
    assert "recommendations" in slotting

    # 3. Test Pick Path TSP Optimization
    tsp_resp = await client.post(
        "/api/v1/ai/pick-path/optimize",
        json={
            "warehouse_id": wh["id"],
            "start_point": [0.0, 0.0],
            "locations": [
                {"location_id": str(uuid.uuid4()), "location_code": "LOC-A", "x": 10.0, "y": 50.0, "z": 0.0},
                {"location_id": str(uuid.uuid4()), "location_code": "LOC-B", "x": 2.0, "y": 3.0, "z": 0.0},
                {"location_id": str(uuid.uuid4()), "location_code": "LOC-C", "x": 5.0, "y": 12.0, "z": 0.0},
                {"location_id": str(uuid.uuid4()), "location_code": "LOC-D", "x": 1.0, "y": 2.0, "z": 0.0},
                {"location_id": str(uuid.uuid4()), "location_code": "LOC-E", "x": 12.0, "y": 48.0, "z": 0.0},
            ],
        },
        headers=admin_headers,
    )
    assert tsp_resp.status_code == 200
    tsp = tsp_resp.json()
    assert tsp["warehouse_id"] == wh["id"]
    assert len(tsp["optimized_path"]) == 5
    # The optimized path should yield savings or equal distance
    assert tsp["total_optimized_distance"] <= tsp["total_original_distance"]
    # The first visited node from (0,0) should be LOC-D at (1,2) or LOC-B at (2,3)
    first_loc = tsp["optimized_path"][0]["location_code"]
    assert first_loc in ("LOC-D", "LOC-B")

    # 4. Test Anomaly Detection Engine
    # Add a huge abnormal adjustment to trigger anomaly detection
    await client.post(
        "/api/v1/inventory/adjustments",
        json={
            "warehouse_id": wh["id"],
            "location_id": loc["id"],
            "product_id": prod_fast["id"],
            "qty_delta": "-99.00",
            "reason": "Massive unexplained shrinkage incident",
        },
        headers=admin_headers,
    )

    anom_resp = await client.get(
        f"/api/v1/ai/anomalies/{wh['id']}?days=60&z_threshold=1.5",
        headers=admin_headers,
    )
    assert anom_resp.status_code == 200
    anomalies = anom_resp.json()
    assert anomalies["warehouse_id"] == wh["id"]
    assert anomalies["anomalies_detected"] >= 1
    assert any(a["product_sku"] == "AI-FAST-01" for a in anomalies["anomalies"])

    # 5. Test WMS Operations Copilot Queries
    # 5a. Bottleneck query
    copilot_bneck = await client.post(
        "/api/v1/ai/copilot/query",
        json={
            "warehouse_id": wh["id"],
            "prompt": "Identify any bottleneck in order processing or shipments",
        },
        headers=admin_headers,
    )
    assert copilot_bneck.status_code == 200
    bneck_res = copilot_bneck.json()
    assert bneck_res["intent"] == "BOTTLENECK_ANALYSIS"
    assert len(bneck_res["insights"]) > 0

    # 5b. Stockout query
    copilot_stock = await client.post(
        "/api/v1/ai/copilot/query",
        json={
            "warehouse_id": wh["id"],
            "prompt": "Are there any stockout risks or low stock SKUs?",
        },
        headers=admin_headers,
    )
    assert copilot_stock.status_code == 200
    stock_res = copilot_stock.json()
    assert stock_res["intent"] == "STOCKOUT_RISK_ASSESSMENT"

    # 5c. Replenishment advisory
    copilot_repl = await client.post(
        "/api/v1/ai/copilot/query",
        json={
            "warehouse_id": wh["id"],
            "prompt": "Evaluate pick zone stock levels and replenishment advisory",
        },
        headers=admin_headers,
    )
    assert copilot_repl.status_code == 200
    assert copilot_repl.json()["intent"] == "REPLENISHMENT_ADVISORY"

    # 6. Test Time-Series ML Demand Forecasting
    fc_resp = await client.get(
        f"/api/v1/ai/demand-forecast/{wh['id']}?horizon_days=14&lead_time_days=3",
        headers=admin_headers,
    )
    assert fc_resp.status_code == 200
    fc_data = fc_resp.json()
    assert fc_data["warehouse_id"] == wh["id"]
    assert fc_data["forecast_horizon_days"] == 14
    assert len(fc_data["forecasts"]) >= 2
    # Check that safety stock and reorder point are calculated
    for f in fc_data["forecasts"]:
        assert f["recommended_safety_stock"] > 0
        assert f["reorder_point"] >= f["recommended_safety_stock"]
        assert f["trend_direction"] in ("INCREASING", "STABLE", "DECREASING")
