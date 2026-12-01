"""Seed the database with reference data and optional demonstration stock."""
import argparse
import json
import os

from sqlalchemy import create_engine, select, text
from sqlalchemy.dialects.postgresql import insert

from .base import Base
from . import models  # noqa: F401

REFERENCE_DATA = {
    "uoms": ("EA", "CASE", "KG", "L"),
    "stock_statuses": ("AVAILABLE", "QC_HOLD", "QUARANTINE", "DAMAGED"),
    "adjustment_reasons": ("OPENING", "DAMAGE", "SHRINKAGE", "FOUND", "EXPIRY", "SCRAP"),
}


def seed_reference(connection):
    for table_name, codes in REFERENCE_DATA.items():
        table = Base.metadata.tables[f"wms.{table_name}"]
        connection.execute(insert(table).on_conflict_do_nothing(), [{"code": code} for code in codes])


def ensure_row(connection, table_name, match, **values):
    table = Base.metadata.tables[f"wms.{table_name}"]
    for field, value in match.items():
        values[field] = value
    result = connection.execute(insert(table).values(**values).on_conflict_do_nothing().returning(table.c.id))
    identifier = result.scalar_one_or_none()
    if identifier is None:
        identifier = connection.execute(select(table.c.id).filter_by(**match)).scalar_one()
    return identifier


def seed_demo(connection):
    actor = ensure_row(connection, "users", {"email": "demo@wms.invalid"})
    bins = []
    for code in ("DEMO-EAST", "DEMO-WEST"):
        warehouse = ensure_row(connection, "warehouses", {"code": code}, name=code)
        zone = ensure_row(connection, "zones", {"warehouse_id": warehouse, "code": "STORAGE"}, kind="STORAGE")
        location = ensure_row(connection, "locations", {"warehouse_id": warehouse, "code": "A-01"},
                              zone_id=zone, kind="STORAGE")
        bins.append((warehouse, location))

    for tracking in ("NONE", "LOT", "SERIAL", "LOT_SERIAL"):
        sku = ensure_row(connection, "skus", {"code": f"DEMO-{tracking}"}, name=tracking,
                         base_uom="EA", tracking=tracking, rotation="FEFO" if "LOT" in tracking else "FIFO")
        conversions = Base.metadata.tables["wms.sku_uoms"]
        connection.execute(insert(conversions).values(sku_id=sku, uom_code="CASE", factor=12)
                           .on_conflict_do_nothing())
        for index, (warehouse, location) in enumerate(bins, start=1):
            lot = None
            serial = None
            if "LOT" in tracking:
                lot = ensure_row(connection, "lots", {"sku_id": sku, "code": f"DEMO-LOT-{index}"},
                                 expires_on=f"2099-01-{3-index:02}")
            if "SERIAL" in tracking:
                serial = ensure_row(connection, "serials", {"sku_id": sku, "code": f"DEMO-SERIAL-{index}"},
                                    lot_id=lot)
            code = f"DEMO-OPEN-{tracking}-{index}"
            amount = 1 if serial is not None else 12
            adjustment = ensure_row(connection, "adjustments", {"code": code}, warehouse_id=warehouse,
                                    location_id=location, sku_id=sku, reason="OPENING",
                                    delta=amount, status="APPROVED")
            connection.execute(text("""
                SELECT wms.post_stock(:key, :actor, 'ADJUST', :source, CAST(:legs AS jsonb))
            """), {"key": code, "actor": actor, "source": adjustment, "legs": json.dumps([{
                "sku_id": sku, "location_id": location, "qty": amount, "lot_id": lot, "serial_id": serial,
            }])})


def main():
    args_parser = argparse.ArgumentParser(description=__doc__)
    args_parser.add_argument("--demo", action="store_true", help="also seed demonstration inventory")
    args = args_parser.parse_args()
    with create_engine(os.environ["WMS_DATABASE_URL"]).begin() as connection:
        seed_reference(connection)
        if args.demo:
            seed_demo(connection)


if __name__ == "__main__":
    main()
