from decimal import Decimal
from httpx import AsyncClient


async def test_samples_workflow(
    client: AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    # 1. Setup WH, Sample Vault Location, Product
    wh = (
        await client.post(
            "/api/v1/warehouses",
            json={"code": "WH-SMP-01", "name": "Samples Test WH"},
            headers=admin_headers,
        )
    ).json()

    vault_loc = (
        await client.post(
            f"/api/v1/warehouses/{wh['id']}/locations",
            json={"code": "SMP-VAULT-01", "zone_type": "SAMPLE_VAULT"},
            headers=admin_headers,
        )
    ).json()

    product = (
        await client.post(
            "/api/v1/products",
            json={
                "sku": "SMP-PROD-01",
                "name": "Sample Lab Formulation",
                "is_sample_eligible": True,
                "unit_price": "500.00",
            },
            headers=admin_headers,
        )
    ).json()

    # 2. Register Sample Item
    smp_resp = await client.post(
        "/api/v1/samples",
        json={
            "warehouse_id": wh["id"],
            "vault_location_id": vault_loc["id"],
            "product_id": product["id"],
            "category": "QC_RETENTION",
            "initial_qty": "10.00",
            "storage_temp_min": "18.00",
            "storage_temp_max": "24.00",
            "inspect_interval_days": 30,
        },
        headers=admin_headers,
    )
    assert smp_resp.status_code == 201, smp_resp.text
    sample = smp_resp.json()
    assert sample["status"] == "ACTIVE"
    assert Decimal(str(sample["available_qty"])) == Decimal("10.00")
    assert Decimal(str(sample["loaned_qty"])) == Decimal("0.00")

    # 3. Check out loan
    loan_resp = await client.post(
        f"/api/v1/samples/{sample['id']}/loans",
        json={
            "loan_qty": "2.00",
            "purpose": "Quality stability assay and chromatography",
            "due_days": 14,
        },
        headers=admin_headers,
    )
    assert loan_resp.status_code == 201, loan_resp.text
    loan = loan_resp.json()
    assert loan["status"] == "CHECKED_OUT"
    assert Decimal(str(loan["loan_qty"])) == Decimal("2.00")

    # Verify sample status and quantities
    get_sample = await client.get(f"/api/v1/samples/{sample['id']}", headers=admin_headers)
    assert get_sample.status_code == 200
    s_data = get_sample.json()
    assert Decimal(str(s_data["available_qty"])) == Decimal("8.00")
    assert Decimal(str(s_data["loaned_qty"])) == Decimal("2.00")

    # 4. Check in return (partial consumption: 1.5 returned, 0.5 consumed)
    return_resp = await client.post(
        f"/api/v1/samples/loans/{loan['id']}/return",
        json={
            "returned_qty": "1.50",
            "consumed_qty": "0.50",
            "return_note": "0.50 unit consumed during chromatography analysis",
        },
        headers=admin_headers,
    )
    assert return_resp.status_code == 200, return_resp.text
    assert return_resp.json()["status"] == "RETURNED"

    get_sample_after_ret = await client.get(
        f"/api/v1/samples/{sample['id']}", headers=admin_headers
    )
    s_ret = get_sample_after_ret.json()
    assert Decimal(str(s_ret["available_qty"])) == Decimal("9.50")
    assert Decimal(str(s_ret["loaned_qty"])) == Decimal("0.00")
    assert Decimal(str(s_ret["consumed_qty"])) == Decimal("0.50")

    # 5. Add Maintenance log (environmental and integrity inspection)
    maint_resp = await client.post(
        f"/api/v1/samples/{sample['id']}/maintenance",
        json={
            "maintenance_type": "PERIODIC_INSPECTION",
            "recorded_temp_c": "21.50",
            "recorded_humidity_pct": "45.00",
            "packaging_intact": True,
            "notes": "Optimal environmental conditions, vial hermetically sealed",
        },
        headers=admin_headers,
    )
    assert maint_resp.status_code == 201, maint_resp.text
    maint_data = maint_resp.json()
    assert maint_data["outcome"] == "PASSED"

    # 6. Dispose sample
    dispose_resp = await client.post(
        f"/api/v1/samples/{sample['id']}/dispose",
        json={"reason": "Sample testing completed, disposed in bio-safety cabinet"},
        headers=admin_headers,
    )
    assert dispose_resp.status_code == 200, dispose_resp.text
    assert dispose_resp.json()["status"] == "DISPOSED"
