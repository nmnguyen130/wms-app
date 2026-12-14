from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects.postgresql import ENUM as PG_ENUM
from sqlalchemy.exc import DBAPIError

from app.core.database import Base, run_with_retry
from app.main import create_app
from app.modules import discover_models
from app.security.rbac import (
    Permission,
    Principal,
    WarehouseRole,
    has_global_master_write,
    has_warehouse_access,
    has_warehouse_permission,
)

EXPECTED_TABLES = {
    # M1 Foundation + Audit
    "warehouses",
    "document_counters",
    "users",
    "user_warehouse_roles",
    "refresh_tokens",
    "audit_logs",
    # M2 Master Data
    "categories",
    "uoms",
    "products",
    "product_uoms",
    "partners",
    "lots",
    "locations",
    "replenishment_rules",
    # M3 Inventory
    "stock_balances",
    "stock_ledger",
    "inventory_adjustments",
    "inventory_adjustment_lines",
    "cycle_counts",
    "cycle_count_lines",
    # M4 Work Engine
    "work_orders",
    "work_tasks",
    "operation_exceptions",
    # M5 Inbound
    "purchase_orders",
    "purchase_order_lines",
    "receipts",
    "receipt_lines",
    # M6 Outbound
    "sales_orders",
    "sales_order_lines",
    "shipments",
    "packages",
    "package_items",
    "delivery_trips",
    "shipment_events",
    # P2 Returns
    "return_orders",
    "return_order_lines",
    # P2 & P3 Maintenance
    "assets",
    "asset_assignments",
    "maintenance_plans",
    "maintenance_orders",
    "maintenance_order_parts",
}

EXPECTED_MODULES = (
    "audit",
    "auth",
    "catalog",
    "inbound",
    "inventory",
    "locations",
    "maintenance",
    "outbound",
    "partners",
    "reports",
    "returns",
    "warehouses",
    "work",
)


def test_all_41_tables_discovered() -> None:
    discover_models()
    actual = set(Base.metadata.tables.keys())
    assert actual == EXPECTED_TABLES
    assert len(actual) == 41


def test_every_module_has_clean_structure() -> None:
    modules_dir = Path(__file__).resolve().parents[1] / "app" / "modules"
    for mod in EXPECTED_MODULES:
        mod_path = modules_dir / mod
        assert mod_path.is_dir(), f"Missing module dir {mod}"
        for fname in ("__init__.py", "models.py", "schemas.py", "router.py"):
            assert (mod_path / fname).is_file(), f"Missing {mod}/{fname}"
        has_single = (mod_path / "service.py").is_file()
        has_pkg = (mod_path / "services" / "__init__.py").is_file()
        assert has_single ^ has_pkg, f"{mod} must have either service.py or services/__init__.py"


def test_models_have_no_pg_enums_and_no_redundant_indexes() -> None:
    discover_models()
    for table in Base.metadata.tables.values():
        for col in table.columns:
            assert not isinstance(col.type, PG_ENUM), f"PG ENUM found on {table.name}.{col.name}"

    users_idx = {idx.name: idx for idx in Base.metadata.tables["users"].indexes}
    assert "uq_users_email_lower" in users_idx
    expr_sql = str(users_idx["uq_users_email_lower"].expressions[0])
    assert expr_sql == "lower(email)"

    pkg_idx_names = {idx.name for idx in Base.metadata.tables["packages"].indexes}
    assert "ix_packages_shipment" not in pkg_idx_names

    task_idx_names = {idx.name for idx in Base.metadata.tables["work_tasks"].indexes}
    assert "ix_work_tasks_order" not in task_idx_names


async def test_run_with_retry_rolls_back_and_retries_on_deadlock() -> None:
    class _FakeOrigError(Exception):
        sqlstate = "40P01"

    class _FakeDB:
        def __init__(self) -> None:
            self.rollbacks = 0

        async def rollback(self) -> None:
            self.rollbacks += 1

    db = _FakeDB()
    attempts = 0

    async def _flaky() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise DBAPIError("deadlock", {}, _FakeOrigError())
        return "ok"

    result = await run_with_retry(db, _flaky, max_attempts=3, base_delay=0.001)  # type: ignore[arg-type]
    assert result == "ok"
    assert attempts == 3
    assert db.rollbacks == 2


async def test_run_with_retry_does_not_retry_non_transient_error() -> None:
    class _CheckOrigError(Exception):
        sqlstate = "23514"

    class _FakeDB:
        def __init__(self) -> None:
            self.rollbacks = 0

        async def rollback(self) -> None:
            self.rollbacks += 1

    db = _FakeDB()

    async def _fail() -> None:
        raise DBAPIError("check violation", {}, _CheckOrigError())

    with pytest.raises(DBAPIError):
        await run_with_retry(db, _fail, max_attempts=3, base_delay=0.001)  # type: ignore[arg-type]
    assert db.rollbacks == 0


def test_openapi_schema_builds_cleanly() -> None:
    app = create_app()
    client = TestClient(app)
    resp = client.get("/api/v1/openapi.json")
    assert resp.status_code == 200
    spec = resp.json()
    paths = spec["paths"]
    for expected_path in (
        "/api/v1/auth/login",
        "/api/v1/warehouses",
        "/api/v1/products/by-barcode/{barcode}",
        "/api/v1/warehouses/{warehouse_id}/locations/tree",
        "/api/v1/warehouses/{warehouse_id}/inventory/balances",
        "/api/v1/warehouses/{warehouse_id}/adjustments/{adjustment_id}/approve",
        "/api/v1/warehouses/{warehouse_id}/work-orders/claim",
        "/api/v1/warehouses/{warehouse_id}/purchase-orders/{po_id}/issue",
        "/api/v1/warehouses/{warehouse_id}/sales-orders/{so_id}/confirm",
        "/api/v1/warehouses/{warehouse_id}/shipments/{shipment_id}/dispatch",
        "/api/v1/warehouses/{warehouse_id}/replenishment/run",
        "/api/v1/warehouses/{warehouse_id}/cycle-counts/{count_id}/complete",
        "/api/v1/warehouses/{warehouse_id}/returns/{return_id}/approve",
        "/api/v1/warehouses/{warehouse_id}/delivery-trips/{trip_id}/depart",
        "/api/v1/warehouses/{warehouse_id}/assets/{asset_id}/assign",
        "/api/v1/warehouses/{warehouse_id}/maintenance-plans/generate-due",
        "/api/v1/warehouses/{warehouse_id}/maintenance-orders/{order_id}/verify",
        "/api/v1/warehouses/{warehouse_id}/reports/work-overdue",
        "/api/v1/warehouses/{warehouse_id}/reports/lot-trace",
        "/api/v1/warehouses/{warehouse_id}/reports/maintenance-downtime",
    ):
        assert expected_path in paths, f"Missing OpenAPI path {expected_path}"


def test_rbac_extensions() -> None:
    wm = Principal(id=1, warehouse_roles={1: frozenset({WarehouseRole.WAREHOUSE_MANAGER})})
    sup = Principal(id=4, warehouse_roles={1: frozenset({WarehouseRole.SUPERVISOR})})
    inv = Principal(id=2, warehouse_roles={1: frozenset({WarehouseRole.INVENTORY_CONTROLLER})})
    viewer = Principal(id=3, warehouse_roles={1: frozenset({WarehouseRole.VIEWER})})

    assert has_warehouse_permission(wm, 1, Permission.INVENTORY_ADJUST_APPROVE) is True
    assert has_warehouse_permission(wm, 1, Permission.MAINTENANCE_APPROVE) is True
    assert has_warehouse_permission(sup, 1, Permission.MAINTENANCE_APPROVE) is False
    assert has_warehouse_permission(sup, 1, Permission.MAINTENANCE_VERIFY) is True
    assert has_warehouse_permission(inv, 1, Permission.INVENTORY_ADJUST_APPROVE) is False
    assert has_warehouse_permission(inv, 1, Permission.INVENTORY_ADJUST) is True

    assert has_warehouse_access(viewer, 1) is True
    assert has_warehouse_access(viewer, 2) is False

    assert has_global_master_write(inv) is True
    assert has_global_master_write(viewer) is False
