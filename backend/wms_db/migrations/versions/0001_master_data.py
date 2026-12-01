from alembic import op

from backend.wms_db.migrations.ddl import drop_tables, run_sql

revision = "0001"
down_revision = None

TABLES = (
    "users", "warehouses", "user_warehouses", "zones", "locations",
    "categories", "uoms", "skus", "sku_uoms", "barcodes",
    "partners", "partner_roles", "partner_addresses",
)


def upgrade():
    op.execute("CREATE SCHEMA wms")
    run_sql("0001_master_data.sql")
    run_sql("master.sql")


def downgrade():
    drop_tables(*TABLES)
    op.execute("DROP FUNCTION wms.check_hierarchy(), wms.check_sku_uom(), wms.ensure_base_uom(), wms.check_timezone()")
    op.execute("DROP SCHEMA wms")
