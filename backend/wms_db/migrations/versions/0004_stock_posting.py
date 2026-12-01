from backend.wms_db.migrations.ddl import drop_tables, run_sql

revision = "0004"
down_revision = "0003"

TABLES = (
    "receipt_layers", "stock_balances", "stock_reservations", "allocations",
    "pick_confirmations", "package_items", "posting_requests", "stock_postings",
    "stock_ledger", "dispatch_allocations", "audit_log",
)


def upgrade():
    for name in ("0004_stock_posting.sql", "stock.sql", "workflows.sql", "reservations.sql", "security.sql"):
        run_sql(name)


def downgrade():
    run_sql("drop_stock.sql")
    drop_tables(*TABLES)
