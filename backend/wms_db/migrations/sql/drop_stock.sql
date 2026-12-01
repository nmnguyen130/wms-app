DROP VIEW wms.shipment_progress, wms.available_to_promise, wms.reservation_progress,
    wms.allocatable_stock, wms.receipt_progress, wms.transfer_progress, wms.effective_postings,
    wms.stock_reconciliation, wms.posting_lines
-- next
DROP FUNCTION wms.serialize_configuration(), wms.guard_master_change(), wms.guard_document_change(),
    wms.guard_detail_change(), wms.audit_document_change(), wms.reject_history_change(),
    wms.preserve_position_key() CASCADE
-- next
DROP TRIGGER lpn_hierarchy ON wms.license_plates
-- next
DROP FUNCTION wms.post_stock(text,bigint,text,bigint,jsonb),
    wms.reserve_stock(text,bigint,bigint,bigint,numeric,timestamptz),
    wms.allocate_stock(text,bigint,bigint,numeric),
    wms.release_stock(text,bigint,bigint,boolean),
    wms.confirm_pick(text,bigint,bigint,bigint,numeric,bigint),
    wms.pack_stock(text,bigint,bigint,bigint,numeric),
    wms.ship_item(text,bigint,bigint), wms.consume_dispatch_allocations(bigint,jsonb),
    wms.unwind_fulfillment(wms.stock_postings,boolean),
    wms.lock_reservation(bigint), wms.guard_available_stock(bigint), wms.reverse_stock(text,bigint,bigint),
    wms.validate_posting(bigint,text,bigint), wms.validate_receipt(bigint,bigint,numeric),
    wms.apply_stock(text,bigint,text,bigint,jsonb), wms.lock_stock_legs(jsonb),
    wms.position_for(jsonb,text,bigint),
    wms.base_amount(numeric,numeric,boolean), wms.lock_stock(bigint,bigint),
    wms.finish_request(text,text,bigint,jsonb), wms.begin_request(text,text,bigint,jsonb)
