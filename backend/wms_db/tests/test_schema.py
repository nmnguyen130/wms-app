import warnings

import pytest
from sqlalchemy import exc, text
from sqlalchemy.orm import configure_mappers

from backend.wms_db.base import Base
from backend.wms_db.seed import seed_demo
from backend.wms_db.tests.conftest import opening, row, setup


def test_models_configure_without_cycles():
    with warnings.catch_warnings():
        warnings.simplefilter("error", exc.SAWarning)
        configure_mappers()
        assert len(Base.metadata.sorted_tables) == len(Base.metadata.tables)
        assert len(list(Base.registry.mappers)) == len(Base.metadata.tables)


def test_constraints_and_runtime_grants(db):
    ctx = setup(db)
    other = setup(db, "other")
    position = opening(db, ctx, "opening", 1)
    assert db.scalar(text("SELECT current_setting('server_version_num')::integer")) >= 150000
    with pytest.raises(exc.IntegrityError), db.begin_nested():
        db.execute(text("""
            INSERT INTO wms.stock_balances(warehouse_id, location_id, sku_id, stock_status, layer_id)
            SELECT warehouse_id, location_id, sku_id, stock_status, layer_id
            FROM wms.stock_balances WHERE id = :id
        """), {"id": position})
    with pytest.raises(exc.IntegrityError), db.begin_nested():
        row(db, "locations", warehouse_id=ctx.wh, zone_id=other.zone, code="INVALID", kind="STORAGE")
    with pytest.raises(exc.DBAPIError), db.begin_nested():
        db.execute(text("UPDATE wms.locations SET parent_id=id WHERE id=:id"), {"id": ctx.bin})
    with pytest.raises(exc.DBAPIError), db.begin_nested():
        db.execute(text("UPDATE wms.stock_ledger SET delta=0"))
    with pytest.raises(exc.DBAPIError), db.begin_nested():
        db.execute(text("UPDATE wms.skus SET deleted_at=now() WHERE id=:id"), {"id": ctx.sku})
    assert db.scalar(text("SELECT count(*) FROM wms.audit_log WHERE entity = 'skus' AND action = 'INSERT'")) >= 1
    db.execute(text("SET LOCAL ROLE wms_runtime"))
    assert db.scalar(text("SELECT count(*) FROM wms.stock_balances")) >= 1
    with pytest.raises(exc.DBAPIError), db.begin_nested():
        db.execute(text("UPDATE wms.stock_balances SET on_hand=0"))
    with pytest.raises(exc.DBAPIError), db.begin_nested():
        db.execute(text("SELECT wms.lock_stock(1,1)"))
    with pytest.raises(exc.DBAPIError), db.begin_nested():
        db.execute(text("SELECT * FROM wms.audit_log"))


def test_demo_is_idempotent(db):
    seed_demo(db)
    seed_demo(db)
    assert db.scalar(text("SELECT count(*) FROM wms.stock_postings WHERE request_key LIKE 'DEMO-OPEN-%'")) == 8
    assert db.scalar(text("SELECT count(*) FROM wms.stock_reconciliation")) == 0


def test_serial_uniqueness_and_typed_receipt_scope(db):
    ctx = setup(db, tracking="SERIAL")
    serial = row(db, "serials", sku_id=ctx.sku, code="S1")
    opening(db, ctx, "serial-1", 1, serial_id=serial)
    with pytest.raises(exc.IntegrityError), db.begin_nested():
        opening(db, ctx, "serial-duplicate", 1, serial_id=serial)
    other = setup(db, "source")
    po = row(db, "purchase_orders", code="P-OTHER", warehouse_id=other.wh,
             partner_id=other.partner, status="RELEASED")
    line = row(db, "purchase_order_lines", order_id=po, warehouse_id=other.wh, sku_id=other.sku, qty=1)
    receipt = row(db, "receipts", code="R", warehouse_id=ctx.wh, receiving_location_id=ctx.receiving)
    with pytest.raises(exc.IntegrityError), db.begin_nested():
        row(db, "receipt_lines", receipt_id=receipt, warehouse_id=ctx.wh, sku_id=ctx.sku,
            source_kind="PO", purchase_line_id=line, qty=1)
