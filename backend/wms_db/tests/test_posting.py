from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import exc, text

from backend.wms_db.seed import seed_reference
from backend.wms_db.tests.conftest import allocate, call, opening, post, reserve, row, sale, setup


def take(position, amount, **details):
    return {"position_id": position, "qty": -amount, **details}


def put(position, location, amount, **details):
    return {"copy_position_id": position, "location_id": location, "qty": amount, **details}


def credit(db, result):
    return db.scalar(text("SELECT id FROM wms.posting_lines WHERE posting_id=:id AND delta > 0"),
                     {"id": result["posting_id"]})


def receipt(db, ctx, key, amount, source="UNSCHEDULED", **details):
    header = row(db, "receipts", code=key, warehouse_id=ctx.wh, receiving_location_id=ctx.receiving,
                 status="RELEASED")
    return row(db, "receipt_lines", receipt_id=header, warehouse_id=ctx.wh, sku_id=ctx.sku,
               source_kind=source, qty=amount, **details)


def test_receipt_qc_putaway_and_sample_loan(db):
    ctx = setup(db, requires_qc=True)
    po = row(db, "purchase_orders", warehouse_id=ctx.wh, code="PO", partner_id=ctx.partner, status="RELEASED")
    po_line = row(db, "purchase_order_lines", order_id=po, warehouse_id=ctx.wh, sku_id=ctx.sku, qty=8)
    asn = row(db, "asns", warehouse_id=ctx.wh, code="ASN", supplier_id=ctx.partner, status="RELEASED")
    asn_line = row(db, "asn_lines", order_id=asn, warehouse_id=ctx.wh, sku_id=ctx.sku, qty=8,
                   purchase_line_id=po_line)
    line = receipt(db, ctx, "Receipt", 8, source="ASN", asn_line_id=asn_line)
    incoming = {"location_id": ctx.receiving, "sku_id": ctx.sku, "stock_status": "QC_HOLD"}
    first = credit(db, post(db, ctx, "receipt-1", "RECEIPT", line, {**incoming, "qty": 5}))
    second = credit(db, post(db, ctx, "receipt-2", "RECEIPT", line, {**incoming, "qty": 3}))
    with pytest.raises(exc.DBAPIError), db.begin_nested():
        post(db, ctx, "over-receipt", "RECEIPT", line, {**incoming, "qty": 1})

    rejected = row(db, "qc_decisions", receipt_line_id=line, warehouse_id=ctx.wh, sku_id=ctx.sku,
                   qty=2, disposition="REJECT")
    post(db, ctx, "reject", "QC", rejected, take(first, 2),
         put(first, ctx.receiving, 2, stock_status="QUARANTINE"))
    accepted = row(db, "qc_decisions", receipt_line_id=line, warehouse_id=ctx.wh, sku_id=ctx.sku,
                   qty=3, disposition="ACCEPT")
    available = credit(db, post(db, ctx, "accept", "QC", accepted, take(second, 3),
                                put(second, ctx.receiving, 3, stock_status="AVAILABLE")))
    for index, location in enumerate((ctx.bin, ctx.secondary)):
        task = row(db, "putaway_tasks", receipt_line_id=line, warehouse_id=ctx.wh,
                   sku_id=ctx.sku, qty=1, destination_location_id=location)
        post(db, ctx, f"putaway-{index}", "PUTAWAY", task, take(available, 1), put(available, location, 1))

    sample = row(db, "sample_records", code="SAMPLE", warehouse_id=ctx.wh, sku_id=ctx.sku,
                 receipt_line_id=line, qty=1, vault_location_id=ctx.vault)
    retained = credit(db, post(db, ctx, "sample", "SAMPLE", sample, take(available, 1),
                               put(available, ctx.vault, 1)))
    loan = row(db, "sample_loans", sample_id=sample, borrower_id=ctx.partner, qty=1, code="LOAN")
    away = credit(db, post(db, ctx, "loan", "LOAN", loan, take(retained, 1), put(retained, ctx.loan, 1)))
    post(db, ctx, "loan-return", "LOAN_RETURN", loan, take(away, 1), put(away, ctx.vault, 1))
    assert db.execute(text("SELECT received, qc_accepted, put_away FROM wms.receipt_progress")).one() == (8, 3, 2)
    assert db.scalar(text("SELECT count(*) FROM wms.stock_reconciliation")) == 0


def test_fifo_age_fefo_and_reversible_move(db):
    fifo = setup(db)
    old = opening(db, fifo, "old", 4)
    newer = opening(db, fifo, "new", 3)
    legs = (take(old, 4), put(old, fifo.secondary, 4))
    movement = post(db, fifo, "move", "MOVE", None, *legs)
    assert post(db, fifo, "move", "MOVE", None, *legs) == movement
    relocated = credit(db, movement)
    assert relocated > newer
    _, item = sale(db, fifo, "sales", 4)
    reservation = reserve(db, fifo, "reserve", 4, sales=item)
    allocated = allocate(db, fifo, "allocate", reservation, 4)[0]
    assert db.scalar(text("SELECT position_id FROM wms.allocations WHERE id=:id"), {"id": allocated}) == relocated
    with pytest.raises(exc.DBAPIError), db.begin_nested():
        post(db, fifo, "blocked-reversal", "REVERSE", movement["posting_id"])
    call(db, "release_stock('release',:actor,:reservation)", actor=fifo.actor, reservation=reservation)
    reverse = post(db, fifo, "reverse", "REVERSE", movement["posting_id"])
    assert db.scalar(text("SELECT reversal_of FROM wms.stock_postings WHERE id=:id"),
                     {"id": reverse["posting_id"]}) == movement["posting_id"]

    fefo = setup(db, "fefo", "LOT", "FEFO")
    for code, expiry, status in (("expired", "2000-01-01", "AVAILABLE"), ("held", "2099-01-01", "QC_HOLD"),
                                 ("late", "2099-01-03", "AVAILABLE"), ("early", "2099-01-02", "AVAILABLE")):
        lot = row(db, "lots", sku_id=fefo.sku, code=code, expires_on=expiry)
        pos = opening(db, fefo, code, 2, lot_id=lot, stock_status=status)
    _, item = sale(db, fefo, "FEFO sale", 2)
    reserve_id = reserve(db, fefo, "fefo-reserve", 2, sales=item)
    allocation = allocate(db, fefo, "fefo-allocate", reserve_id, 2)[0]
    assert db.scalar(text("SELECT position_id FROM wms.allocations WHERE id=:id"), {"id": allocation}) == pos


def test_cross_warehouse_partial_transfer_and_count(db):
    origin = setup(db)
    dest = setup(db, "dest")
    dest.sku = origin.sku
    position = opening(db, origin, "open", 8)
    transfer = row(db, "transfers", code="TRANSFER", warehouse_id=origin.wh, destination_id=dest.wh,
                   status="RELEASED")
    line = row(db, "transfer_lines", transfer_id=transfer, warehouse_id=origin.wh, destination_id=dest.wh,
               sku_id=origin.sku, qty=6)
    dispatch = row(db, "dispatch_lines", transfer_line_id=line, warehouse_id=origin.wh, destination_id=dest.wh,
                   sku_id=origin.sku, transit_location_id=origin.transit, qty=6)
    reservation = reserve(db, origin, "tr-reserve", 6, transfer=line)
    allocation = allocate(db, origin, "tr-allocate", reservation, 6)[0]
    legs = (take(position, 6, allocation_id=allocation), put(position, origin.transit, 6))
    first_dispatch = post(db, origin, "tr-dispatch", "DISPATCH", dispatch, *legs)
    post(db, origin, "undo-dispatch", "REVERSE", first_dispatch["posting_id"])
    assert db.execute(text("SELECT on_hand,committed FROM wms.stock_balances WHERE id=:id"),
                      {"id": position}).one() == (8, 6)
    transit = credit(db, post(db, origin, "tr-dispatch-again", "DISPATCH", dispatch, *legs))
    assert db.scalar(text("SELECT qty FROM wms.available_to_promise WHERE warehouse_id=:id"),
                     {"id": origin.wh}) == 2
    receiving_line = receipt(db, dest, "transfer-receipt", 6, "TRANSFER", dispatch_line_id=dispatch)
    arrival = credit(db, post(db, dest, "tr-receive-1", "RECEIPT", receiving_line,
                               take(transit, 2), put(transit, dest.receiving, 2)))
    assert db.execute(text("SELECT dispatched,in_transit FROM wms.transfer_progress")).one() == (6, 4)
    with pytest.raises(exc.DBAPIError), db.begin_nested():
        post(db, dest, "tr-receive-over", "RECEIPT", receiving_line, take(transit, 5), put(transit, dest.receiving, 5))
    post(db, dest, "tr-receive-final", "RECEIPT", receiving_line, take(transit, 4), put(transit, dest.receiving, 4))
    task = row(db, "putaway_tasks", receipt_line_id=receiving_line, warehouse_id=dest.wh, sku_id=dest.sku,
               qty=6, destination_location_id=dest.bin)
    post(db, dest, "transfer-putaway", "PUTAWAY", task, take(arrival, 6), put(arrival, dest.bin, 6))

    count = row(db, "cycle_counts", code="COUNT", warehouse_id=dest.wh, location_id=dest.secondary, status="APPROVED")
    observation = row(db, "count_observations", count_id=count, sku_id=dest.sku,
                      stock_status="AVAILABLE", expected_qty=0, observed_qty=2)
    post(db, dest, "found", "COUNT", observation, {"location_id": dest.secondary, "sku_id": dest.sku, "qty": 2})
    assert db.scalar(text("SELECT count(*) FROM wms.stock_reconciliation")) == 0


def test_short_pick_consolidated_shipment_and_partial_rma(db):
    ctx = setup(db)
    opening(db, ctx, "opening", 8)
    shipment = row(db, "shipments", code="SHIP", warehouse_id=ctx.wh,
                   staging_location_id=ctx.staging, status="RELEASED")
    wave = row(db, "waves", code="WAVE", warehouse_id=ctx.wh, status="RELEASED")
    for index in range(2):
        order, item = sale(db, ctx, f"sales-{index}", 3)
        db.execute(text("INSERT INTO wms.wave_lines VALUES (:wave,:line,:warehouse,:sku)"),
                   {"wave": wave, "line": item, "warehouse": ctx.wh, "sku": ctx.sku})
        r = reserve(db, ctx, f"reserve-{index}", 3, sales=item)
        a = allocate(db, ctx, f"allocate-{index}", r, 3)[0]
        pick = call(db, "confirm_pick(:key,:actor,:allocation,:staging,2,:wave)", key=f"pick-{index}",
                    actor=ctx.actor, allocation=a, staging=ctx.staging, wave=wave)
        assert pick["short_qty"] == 1
        package = row(db, "packages", code=f"PKG-{index}", sales_order_id=order, warehouse_id=ctx.wh,
                      shipment_id=shipment)
        package_item = call(db, "pack_stock(:key,:actor,:package,:pick,2)", key=f"pack-{index}",
                             actor=ctx.actor, package=package, pick=pick["pick_id"])
        db.execute(text("UPDATE wms.packages SET status='PACKED' WHERE id=:id"), {"id": package})
        call(db, "ship_item(:key,:actor,:item)", key=f"ship-{index}", actor=ctx.actor,
             item=package_item["package_item_id"])
    assert db.execute(text("SELECT shipped_items,shipped_qty FROM wms.shipment_progress")).one() == (2, 4)
    rma = row(db, "return_orders", code="RMA", partner_id=ctx.partner, warehouse_id=ctx.wh, status="RELEASED")
    rma_line = row(db, "return_lines", order_id=rma, warehouse_id=ctx.wh, sku_id=ctx.sku, qty=2, sales_line_id=item)
    rma_receipt = receipt(db, ctx, "rma-receipt", 2, "RMA", return_line_id=rma_line)
    post(db, ctx, "return", "RECEIPT", rma_receipt,
         {"location_id": ctx.receiving, "sku_id": ctx.sku, "qty": 1, "stock_status": "QC_HOLD"})
    assert db.scalar(text("SELECT received FROM wms.receipt_progress WHERE receipt_line_id=:id"),
                     {"id": rma_receipt}) == 1


def test_two_sessions_cannot_overreserve(database):
    with database.begin() as conn:
        seed_reference(conn)
        ctx = setup(conn, "concurrent")
        opening(conn, ctx, "opening-concurrent", 5)
        _, item1 = sale(conn, ctx, "concurrent-sale-1", 4)
        _, item2 = sale(conn, ctx, "concurrent-sale-2", 4)
    started = Event()

    def competing_reservation():
        with database.begin() as second:
            started.set()
            reserve(second, ctx, "concurrent-2", 4, sales=item2)

    with ThreadPoolExecutor(max_workers=1) as executor:
        with database.begin() as first:
            reserve(first, ctx, "concurrent-1", 4, sales=item1)
            outcome = executor.submit(competing_reservation)
            assert started.wait(timeout=5)
        with pytest.raises(exc.DBAPIError, match="available stock"):
            outcome.result(timeout=5)


def test_allocation_blocks_concurrent_stock_reduction(database):
    with database.begin() as conn:
        seed_reference(conn)
        ctx = setup(conn, "alloc-move")
        held = opening(conn, ctx, "opening-move", 5)
        _, item = sale(conn, ctx, "sale-move", 4)
        res = reserve(conn, ctx, "hold-move", 4, sales=item)
        adjustment = row(conn, "adjustments", code="remove-move", warehouse_id=ctx.wh,
                         location_id=ctx.bin, sku_id=ctx.sku, reason="SHRINKAGE", delta=-2, status="APPROVED")
    started = Event()

    def competing_adjustment():
        with database.begin() as second:
            started.set()
            post(second, ctx, "remove-move", "ADJUST", adjustment, take(held, 2))

    with ThreadPoolExecutor(max_workers=1) as executor:
        with database.begin() as first:
            allocate(first, ctx, "allocation-move", res, 4)
            outcome = executor.submit(competing_adjustment)
            assert started.wait(timeout=5)
        with pytest.raises(exc.IntegrityError, match="ck_stock_balances_stock"):
            outcome.result(timeout=5)


def test_concurrent_receipts_cannot_spend_same_dispatch(database):
    with database.begin() as conn:
        seed_reference(conn)
        origin = setup(conn, "concurrent-dispatch")
        dest = setup(conn, "concurrent-receipt")
        dest.sku = origin.sku
        position = opening(conn, origin, "concurrent-origin-opening", 4)
        transfer = row(conn, "transfers", code="CONCURRENT", warehouse_id=origin.wh,
                       destination_id=dest.wh, status="RELEASED")
        line = row(conn, "transfer_lines", transfer_id=transfer, warehouse_id=origin.wh,
                   destination_id=dest.wh, sku_id=origin.sku, qty=4)
        dispatch = row(conn, "dispatch_lines", transfer_line_id=line, warehouse_id=origin.wh,
                       destination_id=dest.wh, sku_id=origin.sku, transit_location_id=origin.transit, qty=4)
        reservation = reserve(conn, origin, "reserve-concurrent-dispatch", 4, transfer=line)
        allocation = allocate(conn, origin, "allocate-concurrent-dispatch", reservation, 4)[0]
        transit = credit(conn, post(conn, origin, "dispatch-concurrent-stock", "DISPATCH", dispatch,
                                    take(position, 4, allocation_id=allocation), put(position, origin.transit, 4)))
        first_line = receipt(conn, dest, "CONCURRENT-FIRST", 3, "TRANSFER", dispatch_line_id=dispatch)
        second_line = receipt(conn, dest, "CONCURRENT-SECOND", 3, "TRANSFER", dispatch_line_id=dispatch)
    started = Event()

    def receive_second():
        with database.begin() as second:
            started.set()
            post(second, dest, "concurrent-receive-second", "RECEIPT", second_line,
                 take(transit, 3), put(transit, dest.receiving, 3))

    with ThreadPoolExecutor(max_workers=1) as executor:
        with database.begin() as first:
            post(first, dest, "concurrent-receive-first", "RECEIPT", first_line,
                 take(transit, 3), put(transit, dest.receiving, 3))
            outcome = executor.submit(receive_second)
            assert started.wait(timeout=5)
        with pytest.raises(exc.IntegrityError, match="ck_stock_balances_stock"):
            outcome.result(timeout=5)
    with database.connect() as conn:
        assert conn.scalar(text("SELECT in_transit FROM wms.transfer_progress WHERE dispatch_line_id=:id"),
                           {"id": dispatch}) == 1


def test_shipment_reversal_restores_staged_commitment(db):
    ctx = setup(db)
    origin = opening(db, ctx, "open", 3)
    order, sales_line = sale(db, ctx, "sale", 3)
    reservation = reserve(db, ctx, "reserve", 3, sales=sales_line)
    allocation = allocate(db, ctx, "allocate", reservation, 3)[0]
    pick = call(db, "confirm_pick('pick',:actor,:allocation,:staging,3)",
                actor=ctx.actor, allocation=allocation, staging=ctx.staging)
    shipment = row(db, "shipments", code="SHIP", warehouse_id=ctx.wh,
                   staging_location_id=ctx.staging, status="RELEASED")
    package = row(db, "packages", code="PACK", sales_order_id=order,
                  warehouse_id=ctx.wh, shipment_id=shipment)
    item = call(db, "pack_stock('pack',:actor,:package,:pick,3)", actor=ctx.actor,
                package=package, pick=pick["pick_id"])["package_item_id"]
    db.execute(text("UPDATE wms.packages SET status='PACKED' WHERE id=:id"), {"id": package})
    shipping = call(db, "ship_item('ship',:actor,:item)", actor=ctx.actor, item=item)
    post(db, ctx, "undo-ship", "REVERSE", shipping["posting_id"])
    assert db.execute(text("SELECT fulfilled,physical FROM wms.reservation_progress WHERE id=:id"),
                      {"id": reservation}).one() == (0, 3)
    db.execute(text("UPDATE wms.packages SET status='CANCELLED' WHERE id=:id"), {"id": package})
    post(db, ctx, "undo-pick", "REVERSE", pick["posting_id"])
    assert db.execute(text("SELECT on_hand,committed FROM wms.stock_balances WHERE id=:id"), {"id": origin}).one() == (3, 3)
    assert db.scalar(text("SELECT count(*) FROM wms.stock_reconciliation")) == 0


def test_lpn_tree_moves_atomically(db):
    ctx = setup(db)
    pallet = row(db, "license_plates", code="PALLET", kind="PALLET")
    carton = row(db, "license_plates", code="CARTON", kind="CARTON", parent_id=pallet)
    first = opening(db, ctx, "pallet-opening", 2, lpn_id=pallet)
    second = opening(db, ctx, "carton-opening", 1, lpn_id=carton)
    with pytest.raises(exc.DBAPIError, match="co-located"), db.begin_nested():
        post(db, ctx, "split-lpn", "MOVE", None, take(second, 1), put(second, ctx.secondary, 1))
    post(db, ctx, "move-tree", "MOVE", None, take(first, 2), put(first, ctx.secondary, 2),
         take(second, 1), put(second, ctx.secondary, 1))
    assert db.scalar(text("SELECT count(*) FROM wms.stock_balances WHERE on_hand > 0 AND location_id=:id"),
                     {"id": ctx.secondary}) == 2


def test_conversion_snapshot_and_failed_request_rollback(db):
    ctx = setup(db)
    db.execute(text("INSERT INTO wms.sku_uoms VALUES (:sku, 'CASE', 12, NULL)"), {"sku": ctx.sku})
    line = receipt(db, ctx, "case-receipt", 12)
    data = {"location_id": ctx.receiving, "sku_id": ctx.sku, "uom": "CASE"}
    with pytest.raises(exc.DBAPIError, match="represented exactly"), db.begin_nested():
        post(db, ctx, "convert-one", "RECEIPT", line, {**data, "qty": 0.00000001})
    db.execute(text("SET LOCAL ROLE wms_runtime"))
    result = post(db, ctx, "convert-one", "RECEIPT", line, {**data, "qty": 1})
    assert result == post(db, ctx, "convert-one", "RECEIPT", line, {**data, "qty": 1})
    assert db.execute(text("""SELECT delta, entered_qty, entered_uom, conversion
                             FROM wms.stock_ledger WHERE posting_id=:id"""),
                      {"id": result["posting_id"]}).one() == (12, 1, "CASE", 12)
    with pytest.raises(exc.IntegrityError, match="already used"), db.begin_nested():
        post(db, ctx, "convert-one", "RECEIPT", line, {**data, "qty": 2})
