import os

from alembic import context
from sqlalchemy import create_engine, pool

from backend.wms_db import models  # noqa: F401
from backend.wms_db.base import Base

url = os.environ["WMS_DATABASE_URL"]
options = {
    "target_metadata": Base.metadata,
    "version_table": "wms_alembic_version",
    "version_table_schema": "public",
}


def include_name(name, kind, _parents):
    return kind != "schema" or name == "wms"

if context.is_offline_mode():
    context.configure(url=url, literal_binds=True, **options)
    with context.begin_transaction():
        context.run_migrations()
else:
    with create_engine(url, poolclass=pool.NullPool).connect() as connection:
        context.configure(connection=connection, include_schemas=True, include_name=include_name, **options)
        with context.begin_transaction():
            context.run_migrations()
