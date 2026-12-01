from pathlib import Path

from alembic import op


def run_sql(name):
    sql = (Path(__file__).parent / "sql" / name).read_text(encoding="utf-8")
    # A separator on its own line also works when emitting offline migrations.
    for statement in sql.split("\n-- next\n"):
        if statement.strip():
            op.execute(statement)


def drop_tables(*names):
    for name in reversed(names):
        op.drop_table(name, schema="wms")
