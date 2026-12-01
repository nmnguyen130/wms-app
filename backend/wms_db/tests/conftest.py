import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from backend.wms_db.base import Base
from backend.wms_db.seed import seed_reference


@pytest.fixture(scope="session")
def database():
    url = os.environ.get("WMS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("set WMS_TEST_DATABASE_URL to an empty disposable PostgreSQL database")
    engine = create_engine(url)
    with engine.connect() as connection:
        if connection.scalar(text("SELECT to_regnamespace('wms') IS NOT NULL")):
            pytest.fail("Integration tests require a disposable database without a wms schema")
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("WMS_DATABASE_URL", url)
        command.upgrade(config, "head")
        command.downgrade(config, "base")
        command.upgrade(config, "head")
        try:
            command.check(config)
            yield engine
        finally:
            engine.dispose()
            command.downgrade(config, "base")


@pytest.fixture
def db(database):
    with database.connect() as connection:
        transaction = connection.begin()
        seed_reference(connection)
        yield connection
        transaction.rollback()


def row(db, table_name, **values):
    table = Base.metadata.tables[f"wms.{table_name}"]
    return db.scalar(table.insert().values(**values).returning(table.c.id))


def call(db, expression, **values):
    return db.scalar(text(f"SELECT wms.{expression}"), values)


def post(db, ctx, key, kind, source, *legs):
    return call(db, "post_stock(:key,:actor,:kind,:source,CAST(:legs AS jsonb))",
                key=key, actor=ctx.actor, kind=kind, source=source,
                legs=json.dumps(legs) if legs else None)


def setup(db, suffix="", tracking="NONE", rotation="FIFO", requires_qc=False):
    actor = row(db, "users", email=f"test{suffix}@wms.invalid")
    wh = row(db, "warehouses", code=f"W{suffix}", name="Warehouse")
    zone = row(db, "zones", warehouse_id=wh, code="Z", kind="MIXED")
    places = {kind: row(db, "locations", warehouse_id=wh, zone_id=zone, code=kind, kind=kind)
              for kind in ("STORAGE", "RECEIVING", "STAGING", "TRANSIT", "SAMPLE", "LOAN")}
    secondary = row(db, "locations", warehouse_id=wh, zone_id=zone, code="STORAGE2", kind="STORAGE")
    sku = row(db, "skus", code=f"SKU{suffix}", name="Item", base_uom="EA", tracking=tracking,
              rotation=rotation, requires_qc=requires_qc)
    partner = row(db, "partners", code=f"P{suffix}", name="Partner")
    return SimpleNamespace(actor=actor, wh=wh, zone=zone, sku=sku, partner=partner,
                           bin=places["STORAGE"], receiving=places["RECEIVING"], staging=places["STAGING"],
                           transit=places["TRANSIT"], vault=places["SAMPLE"], loan=places["LOAN"],
                           secondary=secondary)


def opening(db, ctx, key, amount, **dimensions):
    adjustment = row(db, "adjustments", code=key, warehouse_id=ctx.wh, location_id=ctx.bin,
                     sku_id=ctx.sku, reason="OPENING", delta=amount, status="APPROVED")
    post(db, ctx, key, "ADJUST", adjustment,
         {"location_id": ctx.bin, "sku_id": ctx.sku, "qty": amount, **dimensions})
    return db.scalar(text("""
        SELECT b.id FROM wms.stock_balances b
        JOIN wms.stock_ledger e ON e.position_id = b.id
        JOIN wms.stock_postings p ON p.id = e.posting_id
        WHERE p.adjustment_id = :id
    """), {"id": adjustment})


def sale(db, ctx, key, amount):
    order = row(db, "sales_orders", code=key, warehouse_id=ctx.wh, partner_id=ctx.partner, status="RELEASED")
    item = row(db, "sales_order_lines", order_id=order, warehouse_id=ctx.wh, sku_id=ctx.sku, qty=amount)
    return order, item


def reserve(db, ctx, key, amount, sales=None, transfer=None):
    return call(db, "reserve_stock(:key,:actor,:sales,:transfer,:amount)", key=key, actor=ctx.actor,
                sales=sales, transfer=transfer, amount=amount)["reservation_id"]


def allocate(db, ctx, key, reservation, amount):
    return call(db, "allocate_stock(:key,:actor,:reservation,:amount)", key=key, actor=ctx.actor,
                reservation=reservation, amount=amount)["allocation_ids"]
