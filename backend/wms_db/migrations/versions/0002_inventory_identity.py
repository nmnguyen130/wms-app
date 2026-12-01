from backend.wms_db.migrations.ddl import drop_tables, run_sql

revision = "0002"
down_revision = "0001"

TABLES = ("lots", "serials", "license_plates", "stock_statuses", "warehouse_skus")


def upgrade():
    run_sql("0002_inventory_identity.sql")


def downgrade():
    drop_tables(*TABLES)
