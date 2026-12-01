from backend.wms_db.migrations.ddl import drop_tables, run_sql

revision = "0003"
down_revision = "0002"

TABLES = (
    "purchase_orders", "purchase_order_lines", "sales_orders", "sales_order_lines",
    "return_orders", "return_lines", "transfers", "transfer_lines", "dispatch_lines",
    "asns", "asn_lines", "receipts", "receipt_lines", "qc_decisions", "putaway_tasks",
    "waves", "wave_lines", "shipments", "packages", "adjustment_reasons", "adjustments",
    "cycle_counts", "count_observations", "sample_records", "sample_loans",
)


def upgrade():
    run_sql("0003_workflow_documents.sql")


def downgrade():
    drop_tables(*TABLES)
