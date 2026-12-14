"""Phase 1 MVP schema (29 tables, triggers, views, seed)

Revision ID: 0001_phase1_mvp
Revises:
Create Date: 2026-12-13
"""

from alembic import op
from app.core.database import Base
from app.modules import discover_models

revision = "0001_phase1_mvp"
down_revision = None
branch_labels = None
depends_on = None

_UPDATED_AT_TABLES = (
    "warehouses",
    "users",
    "categories",
    "products",
    "partners",
    "locations",
    "replenishment_rules",
    "purchase_orders",
    "receipts",
    "sales_orders",
    "shipments",
    "delivery_trips",
    "stock_balances",
    "inventory_adjustments",
    "cycle_counts",
    "work_orders",
    "operation_exceptions",
    "return_orders",
    "assets",
    "maintenance_plans",
    "maintenance_orders",
)

_DRAFT_DELETE_TABLES = (
    "purchase_orders",
    "sales_orders",
    "inventory_adjustments",
)

_FORBID_DELETE_TABLES = (
    "warehouses",
    "users",
    "document_counters",
    "categories",
    "uoms",
    "products",
    "partners",
    "lots",
    "locations",
    "replenishment_rules",
    "receipts",
    "shipments",
    "packages",
    "delivery_trips",
    "stock_balances",
    "cycle_counts",
    "work_orders",
    "work_tasks",
    "operation_exceptions",
    "return_orders",
    "assets",
    "asset_assignments",
    "maintenance_plans",
    "maintenance_orders",
)

_RLS_WAREHOUSE_TABLES = (
    "document_counters",
    "locations",
    "replenishment_rules",
    "purchase_orders",
    "purchase_order_lines",
    "receipts",
    "receipt_lines",
    "sales_orders",
    "sales_order_lines",
    "shipments",
    "packages",
    "package_items",
    "delivery_trips",
    "shipment_events",
    "stock_balances",
    "stock_ledger",
    "inventory_adjustments",
    "inventory_adjustment_lines",
    "cycle_counts",
    "cycle_count_lines",
    "work_orders",
    "work_tasks",
    "operation_exceptions",
    "return_orders",
    "return_order_lines",
    "assets",
    "asset_assignments",
    "maintenance_plans",
    "maintenance_orders",
    "maintenance_order_parts",
)


def _exec_all(*statements: str) -> None:
    for stmt in statements:
        op.execute(stmt)


def upgrade() -> None:
    discover_models()
    bind = op.get_bind()

    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'qty') THEN
                CREATE DOMAIN qty AS numeric(18,4)
                  CHECK (VALUE <> 'NaN'::numeric AND abs(VALUE) < 1e13);
            END IF;
        END $$;
        """
    )

    Base.metadata.create_all(bind=bind)

    # 1. Generic trigger functions
    _exec_all(
        """
        CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          NEW.updated_at := now();
          RETURN NEW;
        END $$;
        """,
        """
        CREATE OR REPLACE FUNCTION forbid_update_delete() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION '% is append-only (% not allowed)', TG_TABLE_NAME, TG_OP;
        END $$;
        """,
        """
        CREATE OR REPLACE FUNCTION forbid_delete() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'Hard delete on % is forbidden; deactivate or cancel', TG_TABLE_NAME;
        END $$;
        """,
        """
        CREATE OR REPLACE FUNCTION forbid_delete_unless_draft()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.status <> 'DRAFT' THEN
            RAISE EXCEPTION 'Cannot delete % in status % (DRAFT only)', TG_TABLE_NAME, OLD.status;
          END IF;
          RETURN OLD;
        END $$;
        """,
    )

    for tbl in _UPDATED_AT_TABLES:
        op.execute(
            f"CREATE TRIGGER trg_{tbl}_updated_at BEFORE UPDATE ON {tbl} "
            "FOR EACH ROW EXECUTE FUNCTION set_updated_at();"
        )

    for tbl in ("stock_ledger", "audit_logs", "shipment_events"):
        op.execute(
            f"CREATE TRIGGER trg_{tbl}_append_only BEFORE UPDATE OR DELETE ON {tbl} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_update_delete();"
        )
        op.execute(
            f"CREATE TRIGGER trg_{tbl}_no_truncate BEFORE TRUNCATE ON {tbl} "
            "FOR EACH STATEMENT EXECUTE FUNCTION forbid_update_delete();"
        )

    for tbl in _DRAFT_DELETE_TABLES:
        op.execute(
            f"CREATE TRIGGER trg_{tbl}_draft_delete BEFORE DELETE ON {tbl} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_delete_unless_draft();"
        )

    for tbl in _FORBID_DELETE_TABLES:
        op.execute(
            f"CREATE TRIGGER trg_{tbl}_no_delete BEFORE DELETE ON {tbl} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_delete();"
        )

    # 2. Core ledger-driven balance triggers (Section 5.2)
    _exec_all(
        """
        CREATE OR REPLACE FUNCTION stock_ledger_before_insert()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE b stock_balances%ROWTYPE;
        BEGIN
          SELECT * INTO b FROM stock_balances WHERE id = NEW.balance_id FOR UPDATE;
          IF NOT FOUND THEN RAISE EXCEPTION 'balance % not found', NEW.balance_id; END IF;
          NEW.warehouse_id := b.warehouse_id;
          NEW.location_id  := b.location_id;
          NEW.product_id   := b.product_id;
          NEW.lot_id       := b.lot_id;
          NEW.stock_status := b.status;

          PERFORM set_config('wms.ledger_write', 'on', true);
          UPDATE stock_balances
          SET on_hand_qty = on_hand_qty + NEW.qty_change, version = version + 1, updated_at = now()
          WHERE id = b.id;
          PERFORM set_config('wms.ledger_write', 'off', true);

          NEW.balance_after := b.on_hand_qty + NEW.qty_change;
          RETURN NEW;
        END $$;
        """,
        """
        CREATE TRIGGER trg_stock_ledger_bi BEFORE INSERT ON stock_ledger
        FOR EACH ROW EXECUTE FUNCTION stock_ledger_before_insert();
        """,
        """
        CREATE OR REPLACE FUNCTION stock_balances_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'INSERT' THEN
            IF NEW.on_hand_qty <> 0 THEN RAISE EXCEPTION 'new balances start at zero'; END IF;
            RETURN NEW;
          END IF;
          IF NEW.on_hand_qty IS DISTINCT FROM OLD.on_hand_qty
             AND current_setting('wms.ledger_write', true) IS DISTINCT FROM 'on' THEN
            RAISE EXCEPTION 'on_hand_qty can only change through stock_ledger';
          END IF;
          IF (NEW.warehouse_id, NEW.location_id, NEW.product_id, NEW.lot_id, NEW.status)
             IS DISTINCT FROM
             (OLD.warehouse_id, OLD.location_id, OLD.product_id, OLD.lot_id, OLD.status) THEN
            RAISE EXCEPTION 'balance identity is immutable';
          END IF;
          RETURN NEW;
        END $$;
        """,
        """
        CREATE TRIGGER trg_stock_balances_guard BEFORE INSERT OR UPDATE ON stock_balances
        FOR EACH ROW EXECUTE FUNCTION stock_balances_guard();
        """,
    )

    # 3. Domain consistency triggers (Section 3.11)
    _exec_all(
        """
        CREATE OR REPLACE FUNCTION product_uoms_base_row() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE pid bigint; base_u text; cnt integer;
        BEGIN
          pid := COALESCE(NEW.product_id, OLD.product_id);
          IF pid IS NULL THEN
            pid := NEW.id;
          END IF;
          SELECT base_uom INTO base_u FROM products WHERE id = pid;
          IF FOUND THEN
            SELECT count(*) INTO cnt FROM product_uoms
            WHERE product_id = pid AND uom_code = base_u AND base_qty = 1;
            IF cnt <> 1 THEN
              RAISE EXCEPTION
                'Product % must have exactly one base UOM row (% with base_qty=1)', pid, base_u;
            END IF;
          END IF;
          RETURN NULL;
        END $$;
        """,
        """
        CREATE CONSTRAINT TRIGGER trg_product_uoms_base_row
        AFTER INSERT OR UPDATE OR DELETE ON product_uoms
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION product_uoms_base_row();
        """,
        """
        CREATE OR REPLACE FUNCTION products_base_row_check() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE cnt integer;
        BEGIN
          SELECT count(*) INTO cnt FROM product_uoms
          WHERE product_id = NEW.id AND uom_code = NEW.base_uom AND base_qty = 1;
          IF cnt <> 1 THEN
            RAISE EXCEPTION
              'Product % must have base UOM row (% with base_qty=1)', NEW.id, NEW.base_uom;
          END IF;
          RETURN NULL;
        END $$;
        """,
        """
        CREATE CONSTRAINT TRIGGER trg_products_base_row
        AFTER INSERT OR UPDATE OF base_uom ON products
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION products_base_row_check();
        """,
        """
        CREATE OR REPLACE FUNCTION package_items_same_order() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE shp_so bigint; line_so bigint;
        BEGIN
          SELECT s.sales_order_id INTO shp_so
          FROM packages p JOIN shipments s ON s.id = p.shipment_id
          WHERE p.id = NEW.package_id;
          SELECT sales_order_id INTO line_so
          FROM sales_order_lines WHERE id = NEW.sales_order_line_id;
          IF shp_so IS DISTINCT FROM line_so THEN
            RAISE EXCEPTION
              'Package item line % does not match shipment order', NEW.sales_order_line_id;
          END IF;
          RETURN NEW;
        END $$;
        """,
        """
        CREATE TRIGGER trg_package_items_same_order
        BEFORE INSERT OR UPDATE ON package_items
        FOR EACH ROW EXECUTE FUNCTION package_items_same_order();
        """,
        """
        CREATE OR REPLACE FUNCTION work_tasks_source_consistency()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE wo_type text;
        BEGIN
          SELECT work_type INTO wo_type FROM work_orders WHERE id = NEW.work_order_id;
          IF wo_type NOT IN ('PUTAWAY','PICK','MOVE','REPLENISH') THEN
            RAISE EXCEPTION 'work_tasks not allowed for work_type %', wo_type;
          END IF;
          RETURN NEW;
        END $$;
        """,
        """
        CREATE TRIGGER trg_work_tasks_source_consistency
        BEFORE INSERT OR UPDATE ON work_tasks
        FOR EACH ROW EXECUTE FUNCTION work_tasks_source_consistency();
        """,
        """
        CREATE OR REPLACE FUNCTION lot_required() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE req_lot boolean;
        BEGIN
          SELECT requires_lot INTO req_lot FROM products WHERE id = NEW.product_id;
          IF req_lot AND NEW.lot_id IS NULL THEN
            RAISE EXCEPTION 'Product % requires lot_id on %', NEW.product_id, TG_TABLE_NAME;
          END IF;
          RETURN NEW;
        END $$;
        """,
        """
        CREATE TRIGGER trg_receipt_lines_lot_req BEFORE INSERT OR UPDATE ON receipt_lines
        FOR EACH ROW EXECUTE FUNCTION lot_required();
        """,
        """
        CREATE TRIGGER trg_inv_adj_lines_lot_req
        BEFORE INSERT OR UPDATE ON inventory_adjustment_lines
        FOR EACH ROW EXECUTE FUNCTION lot_required();
        """,
        """
        CREATE TRIGGER trg_stock_balances_lot_req BEFORE INSERT OR UPDATE ON stock_balances
        FOR EACH ROW EXECUTE FUNCTION lot_required();
        """,
        """
        CREATE TRIGGER trg_return_order_lines_lot_req BEFORE INSERT OR UPDATE ON return_order_lines
        FOR EACH ROW EXECUTE FUNCTION lot_required();
        """,
    )

    # 4. Views (Section 3.11)
    _exec_all(
        """
        CREATE VIEW v_stock_available AS
        SELECT warehouse_id, product_id, lot_id, location_id,
               on_hand_qty - reserved_qty AS available_qty
        FROM stock_balances
        WHERE status = 'AVAILABLE' AND on_hand_qty > reserved_qty;
        """,
        """
        CREATE VIEW v_user_workload AS
        SELECT wo.warehouse_id, wo.assigned_to AS user_id,
               count(*) FILTER (WHERE wo.status = 'ASSIGNED')    AS assigned_orders,
               count(*) FILTER (WHERE wo.status = 'IN_PROGRESS') AS in_progress_orders,
               count(*) FILTER (WHERE wo.due_at < now())         AS overdue_orders,
               coalesce(sum(t.pending_tasks), 0)                 AS pending_tasks
        FROM work_orders wo
        LEFT JOIN LATERAL (
          SELECT count(*) AS pending_tasks FROM work_tasks k
          WHERE k.work_order_id = wo.id AND k.status = 'PENDING'
        ) t ON true
        WHERE wo.status IN ('ASSIGNED','IN_PROGRESS')
        GROUP BY wo.warehouse_id, wo.assigned_to;
        """,
        """
        CREATE VIEW v_work_overdue AS
        SELECT wo.id AS work_order_id, wo.warehouse_id, wo.code, wo.work_type, wo.status,
               wo.priority, wo.assigned_to, wo.due_at,
               EXTRACT(EPOCH FROM (now() - wo.due_at)) / 3600.0 AS overdue_hours
        FROM work_orders wo
        WHERE wo.status IN ('OPEN','ASSIGNED','IN_PROGRESS','PENDING_REVIEW')
          AND wo.due_at IS NOT NULL
          AND wo.due_at < now();
        """,
        """
        CREATE VIEW v_lot_trace AS
        SELECT sl.id AS ledger_id, sl.txn_id, sl.warehouse_id, sl.product_id,
               p.sku, p.name AS product_name,
               sl.lot_id, lo.lot_number, lo.expiry_date,
               sl.location_id, loc.code AS location_code,
               sl.stock_status, sl.qty_change, sl.balance_after,
               sl.movement_type, sl.source_type, sl.source_id, sl.source_code,
               sl.reason_code, sl.performed_by, u.full_name AS performed_by_name,
               sl.note, sl.created_at
        FROM stock_ledger sl
        JOIN products p ON p.id = sl.product_id
        JOIN locations loc ON loc.id = sl.location_id
        JOIN users u ON u.id = sl.performed_by
        LEFT JOIN lots lo ON lo.id = sl.lot_id;
        """,
    )

    # 4b. Row-Level Security policies (enabled in production via non-superuser app role)
    for tbl in _RLS_WAREHOUSE_TABLES:
        op.execute(
            f"""
            CREATE POLICY wms_wh_isolation ON {tbl}
            USING (
                current_setting('app.is_system_admin', true) = 'true'
                OR warehouse_id = ANY(
                    COALESCE(
                        string_to_array(
                            nullif(current_setting('app.warehouse_ids', true), ''), ','
                        )::bigint[],
                        ARRAY[]::bigint[]
                    )
                )
            );
            """
        )

    # 5. Seed system service account + base UOMs
    _exec_all(
        """
        INSERT INTO users (
          email, password_hash, full_name, is_system_admin, is_service_account, is_active
        )
        VALUES ('system@wms.internal', NULL, 'WMS System Service Account', false, true, true)
        ON CONFLICT DO NOTHING;
        """,
        """
        INSERT INTO uoms (code, name, decimals) VALUES
          ('PCS', 'Pieces', 0),
          ('KG', 'Kilograms', 3),
          ('BOX', 'Box', 0),
          ('CASE', 'Case', 0),
          ('PALLET', 'Pallet', 0)
        ON CONFLICT DO NOTHING;
        """,
    )


def downgrade() -> None:
    discover_models()
    _exec_all(
        "DROP VIEW IF EXISTS v_lot_trace;",
        "DROP VIEW IF EXISTS v_work_overdue;",
        "DROP VIEW IF EXISTS v_user_workload;",
        "DROP VIEW IF EXISTS v_stock_available;",
    )
    Base.metadata.drop_all(bind=op.get_bind())
    _exec_all(
        "DROP FUNCTION IF EXISTS lot_required() CASCADE;",
        "DROP FUNCTION IF EXISTS work_tasks_source_consistency() CASCADE;",
        "DROP FUNCTION IF EXISTS package_items_same_order() CASCADE;",
        "DROP FUNCTION IF EXISTS products_base_row_check() CASCADE;",
        "DROP FUNCTION IF EXISTS product_uoms_base_row() CASCADE;",
        "DROP FUNCTION IF EXISTS stock_balances_guard() CASCADE;",
        "DROP FUNCTION IF EXISTS stock_ledger_before_insert() CASCADE;",
        "DROP FUNCTION IF EXISTS forbid_delete_unless_draft() CASCADE;",
        "DROP FUNCTION IF EXISTS forbid_delete() CASCADE;",
        "DROP FUNCTION IF EXISTS forbid_update_delete() CASCADE;",
        "DROP FUNCTION IF EXISTS set_updated_at() CASCADE;",
        "DROP DOMAIN IF EXISTS qty;",
    )
