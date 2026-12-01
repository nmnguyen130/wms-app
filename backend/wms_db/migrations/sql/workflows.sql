CREATE VIEW wms.effective_postings AS
SELECT p.* FROM wms.stock_postings p
WHERE p.kind <> 'REVERSE' AND NOT EXISTS (
    SELECT FROM wms.stock_postings reversal WHERE reversal.reversal_of = p.id
)
-- next
CREATE FUNCTION wms.validate_receipt(posting bigint, source bigint, inbound numeric)
RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    r record;
    cap numeric;
    prior numeric;
    po bigint;
    sale bigint;
BEGIN
    SELECT rl.*, rh.receiving_location_id, rh.status AS receipt_status, s.requires_qc
    INTO STRICT r FROM receipt_lines rl JOIN receipts rh ON rh.id = rl.receipt_id
        JOIN skus s ON s.id = rl.sku_id WHERE rl.id = source;
    IF r.receipt_status <> 'RELEASED' OR inbound <= 0 OR EXISTS (
        SELECT FROM posting_lines p WHERE p.posting_id = posting AND (
            p.sku_id <> r.sku_id OR
            (p.delta > 0 AND (p.location_id <> r.receiving_location_id OR p.location_kind <> 'RECEIVING'
                OR p.stock_status <> CASE WHEN r.requires_qc OR r.source_kind = 'RMA'
                                         THEN 'QC_HOLD' ELSE 'AVAILABLE' END
                OR p.receipt_line_id IS DISTINCT FROM source)) OR
            (p.delta < 0 AND (r.dispatch_line_id IS NULL OR
                            p.dispatch_line_id IS DISTINCT FROM r.dispatch_line_id))
        )
    ) THEN
        RAISE EXCEPTION 'Receipt must post released stock to its receiving location and custody';
    END IF;

    SELECT coalesce(sum(e.delta), 0) INTO prior FROM effective_postings p
    JOIN stock_ledger e ON e.posting_id = p.id
    WHERE p.receipt_line_id = source AND e.delta > 0 AND p.id <> posting;
    IF prior + inbound > r.qty THEN
        RAISE EXCEPTION 'Receipt line quantity exceeded';
    END IF;

    po := r.purchase_line_id;
    IF r.asn_line_id IS NOT NULL THEN
        SELECT l.qty, l.purchase_line_id INTO cap, po
        FROM asn_lines l JOIN asns a ON a.id = l.order_id
        WHERE l.id = r.asn_line_id AND a.status = 'RELEASED'
          AND (l.purchase_line_id IS NULL OR EXISTS (
              SELECT FROM purchase_order_lines pol JOIN purchase_orders ord ON ord.id = pol.order_id
              WHERE pol.id = l.purchase_line_id AND ord.partner_id = a.supplier_id
          ));
        SELECT coalesce(sum(e.delta), 0) INTO prior
        FROM effective_postings p JOIN stock_ledger e ON e.posting_id = p.id
        JOIN receipt_lines other ON other.id = p.receipt_line_id
        WHERE other.asn_line_id = r.asn_line_id AND e.delta > 0 AND p.id <> posting;
        IF cap IS NULL OR prior + inbound > cap THEN
            RAISE EXCEPTION 'ASN must be released and its quantity cannot be exceeded';
        END IF;
    END IF;
    IF po IS NOT NULL THEN
        SELECT l.qty INTO cap FROM purchase_order_lines l JOIN purchase_orders o ON o.id = l.order_id
        WHERE l.id = po AND o.status = 'RELEASED';
        SELECT coalesce(sum(e.delta), 0) INTO prior
        FROM effective_postings p JOIN stock_ledger e ON e.posting_id = p.id
        JOIN receipt_lines other ON other.id = p.receipt_line_id
        LEFT JOIN asn_lines a ON a.id = other.asn_line_id
        WHERE coalesce(other.purchase_line_id, a.purchase_line_id) = po AND e.delta > 0 AND p.id <> posting;
        IF cap IS NULL OR prior + inbound > cap THEN
            RAISE EXCEPTION 'PO must be released and its quantity cannot be exceeded';
        END IF;
    END IF;
    IF r.return_line_id IS NOT NULL THEN
        SELECT l.qty, l.sales_line_id INTO cap, sale FROM return_lines l JOIN return_orders o ON o.id = l.order_id
        WHERE l.id = r.return_line_id AND o.status = 'RELEASED';
        SELECT coalesce(sum(e.delta), 0) INTO prior FROM effective_postings p
        JOIN stock_ledger e ON e.posting_id = p.id JOIN receipt_lines other ON other.id = p.receipt_line_id
        WHERE other.return_line_id = r.return_line_id AND e.delta > 0 AND p.id <> posting;
        IF cap IS NULL OR prior + inbound > cap THEN
            RAISE EXCEPTION 'RMA must be released and its quantity cannot be exceeded';
        END IF;
        IF sale IS NOT NULL THEN
            PERFORM 1 FROM sales_order_lines WHERE id = sale FOR UPDATE;
            SELECT sum(-e.delta) INTO cap FROM effective_postings p
            JOIN package_items i ON i.id = p.package_item_id
            JOIN pick_confirmations pc ON pc.id = i.pick_id
            JOIN sales_orders so ON so.id = pc.sales_order_id
            JOIN return_lines rmal ON rmal.id = r.return_line_id
            JOIN return_orders rmao ON rmao.id = rmal.order_id AND rmao.partner_id = so.partner_id
            JOIN stock_ledger e ON e.posting_id = p.id WHERE pc.sales_line_id = sale;
            SELECT coalesce(sum(e.delta), 0) INTO prior
            FROM effective_postings p JOIN stock_ledger e ON e.posting_id = p.id
            JOIN receipt_lines other ON other.id = p.receipt_line_id
            JOIN return_lines rl ON rl.id = other.return_line_id
            WHERE rl.sales_line_id = sale AND e.delta > 0 AND p.id <> posting;
            IF cap IS NULL OR prior + inbound > cap THEN
                RAISE EXCEPTION 'Linked RMA exceeds shipped quantity or customer does not match';
            END IF;
        END IF;
    END IF;
    IF r.dispatch_line_id IS NOT NULL AND (
        SELECT coalesce(sum(delta), 0) FROM posting_lines WHERE posting_id = posting AND delta < 0
    ) <> -inbound THEN
        RAISE EXCEPTION 'Transfer receipt must consume matching in-transit stock';
    END IF;
END
$$
-- next
CREATE FUNCTION wms.validate_posting(posting bigint, operation text, source bigint)
RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    inbound numeric;
    outbound numeric;
    doc record;
    expected numeric;
BEGIN
    SELECT coalesce(sum(delta) FILTER (WHERE delta > 0), 0),
           -coalesce(sum(delta) FILTER (WHERE delta < 0), 0) INTO inbound, outbound
    FROM posting_lines WHERE posting_id = posting;

    IF operation IN ('MOVE','QC','PUTAWAY','PICK','DISPATCH','SAMPLE','LOAN','LOAN_RETURN')
       OR (operation = 'RECEIPT' AND outbound > 0) THEN
        IF inbound = 0 OR EXISTS (
            SELECT FROM posting_lines p WHERE p.posting_id = posting
            GROUP BY p.sku_id, p.layer_id, p.lot_id, p.serial_id HAVING sum(p.delta) <> 0
        ) THEN
            RAISE EXCEPTION 'Internal movement must conserve SKU, receipt layer, lot and serial';
        END IF;
    END IF;
    IF operation IN ('MOVE','PUTAWAY','PICK','DISPATCH','SAMPLE','LOAN','LOAN_RETURN')
       AND EXISTS (
           SELECT FROM posting_lines p WHERE p.posting_id = posting
           GROUP BY p.sku_id, p.layer_id, p.lot_id, p.serial_id, p.stock_status
           HAVING sum(p.delta) <> 0
       ) THEN
        RAISE EXCEPTION 'Movement cannot change stock disposition';
    END IF;
    IF operation = 'MOVE' AND (
        (SELECT count(DISTINCT warehouse_id) FROM posting_lines WHERE posting_id = posting) <> 1
        OR EXISTS (SELECT FROM posting_lines WHERE posting_id = posting
                              AND location_kind <> 'STORAGE')
    ) THEN
        RAISE EXCEPTION 'Internal moves require storage locations in the same warehouse';
    ELSIF operation = 'RECEIPT' THEN
        PERFORM validate_receipt(posting, source, inbound);
    ELSIF operation = 'QC' THEN
        SELECT * INTO STRICT doc FROM qc_decisions WHERE id = source;
        IF doc.status <> 'APPROVED' OR inbound <> doc.qty OR EXISTS (
            SELECT FROM posting_lines p WHERE p.posting_id = posting
            AND (p.receipt_line_id IS DISTINCT FROM doc.receipt_line_id OR p.location_kind <> 'RECEIVING'
                OR (p.delta < 0 AND p.stock_status <> 'QC_HOLD')
                OR (p.delta > 0 AND p.stock_status <> CASE WHEN doc.disposition = 'ACCEPT'
                                                        THEN 'AVAILABLE' ELSE 'QUARANTINE' END))
        ) OR EXISTS (
            SELECT FROM posting_lines p WHERE p.posting_id = posting
            GROUP BY p.location_id, p.sku_id, p.layer_id, p.lot_id, p.serial_id, p.lpn_id
            HAVING sum(p.delta) <> 0
        ) THEN
            RAISE EXCEPTION 'QC requires stock in hold from the associated receipt and a matching disposition';
        END IF;
    ELSIF operation = 'PUTAWAY' THEN
        SELECT * INTO STRICT doc FROM putaway_tasks WHERE id = source;
        IF doc.status <> 'RELEASED' OR inbound <> doc.qty OR EXISTS (
            SELECT FROM posting_lines p WHERE p.posting_id = posting
            AND (p.receipt_line_id IS DISTINCT FROM doc.receipt_line_id OR p.stock_status = 'QC_HOLD'
                OR (p.delta < 0 AND p.location_kind <> 'RECEIVING')
                OR (p.delta > 0 AND (p.location_id <> doc.destination_location_id OR p.location_kind <> 'STORAGE')))
        ) THEN
            RAISE EXCEPTION 'Putaway must move inspected receipt stock to the assigned storage location';
        END IF;
    ELSIF operation = 'DISPATCH' THEN
        SELECT dl.*, t.status AS transfer_status, tl.qty AS requested
        INTO STRICT doc FROM dispatch_lines dl JOIN transfer_lines tl ON tl.id = dl.transfer_line_id
            JOIN transfers t ON t.id = tl.transfer_id WHERE dl.id = source;
        SELECT coalesce(sum(e.delta), 0) INTO expected FROM effective_postings p
        JOIN dispatch_lines d ON d.id = p.dispatch_line_id JOIN stock_ledger e ON e.posting_id = p.id
        WHERE d.transfer_line_id = doc.transfer_line_id AND e.delta > 0;
        IF doc.transfer_status <> 'RELEASED' OR inbound <> doc.qty OR expected > doc.requested
           OR EXISTS (
               SELECT FROM posting_lines p WHERE p.posting_id = posting
               AND (p.stock_status <> 'AVAILABLE'
                   OR (p.delta < 0 AND p.location_kind <> 'STORAGE')
                   OR (p.delta > 0 AND p.dispatch_line_id IS DISTINCT FROM source))
           ) THEN
            RAISE EXCEPTION 'Dispatch must consume transfer allocations and move their stock into transit';
        END IF;
    ELSIF operation = 'ADJUST' THEN
        SELECT * INTO STRICT doc FROM adjustments WHERE id = source;
        IF doc.status <> 'APPROVED' OR inbound - outbound <> doc.delta
           OR (inbound > 0 AND outbound > 0) OR EXISTS (
               SELECT FROM posting_lines p WHERE p.posting_id = posting
               AND ((p.location_id,p.sku_id) <> (doc.location_id,doc.sku_id)
                   OR (p.location_kind <> 'STORAGE' AND NOT (
                       p.delta < 0 AND p.location_kind = 'RECEIVING'
                       AND doc.reason IN ('DAMAGE','SCRAP') AND p.stock_status IN ('QUARANTINE','DAMAGED')))
                   OR (p.delta > 0 AND p.receipt_line_id IS NOT NULL))
           ) THEN
            RAISE EXCEPTION 'Adjustment does not match the approved variance';
        END IF;
    ELSIF operation = 'COUNT' THEN
        SELECT o.*, c.location_id, c.status AS count_status INTO STRICT doc
        FROM count_observations o JOIN cycle_counts c ON c.id = o.count_id WHERE o.id = source;
        SELECT coalesce(sum(on_hand), 0) - inbound + outbound INTO expected FROM stock_balances
        WHERE location_id = doc.location_id AND sku_id = doc.sku_id AND lot_id IS NOT DISTINCT FROM doc.lot_id
          AND serial_id IS NOT DISTINCT FROM doc.serial_id AND lpn_id IS NOT DISTINCT FROM doc.lpn_id
          AND stock_status = doc.stock_status;
        IF doc.count_status <> 'APPROVED' OR expected <> doc.expected_qty
           OR inbound - outbound <> doc.observed_qty - doc.expected_qty OR (inbound > 0 AND outbound > 0)
           OR EXISTS (
                SELECT FROM posting_lines p WHERE p.posting_id = posting AND (
                    p.location_kind <> 'STORAGE' OR
                    (p.location_id,p.sku_id,p.lot_id,p.serial_id,p.lpn_id,p.stock_status)
                    IS DISTINCT FROM (doc.location_id,doc.sku_id,doc.lot_id,doc.serial_id,doc.lpn_id,doc.stock_status))
           ) THEN
            RAISE EXCEPTION 'Count variance is stale or differs from the observation';
        END IF;
    ELSIF operation = 'SAMPLE' THEN
        SELECT * INTO STRICT doc FROM sample_records WHERE id = source;
        IF doc.status <> 'RELEASED' OR inbound <> doc.qty OR EXISTS (
            SELECT FROM posting_lines p WHERE p.posting_id = posting
            AND (p.receipt_line_id IS DISTINCT FROM doc.receipt_line_id OR p.stock_status <> 'AVAILABLE'
                OR (p.delta < 0 AND p.location_kind NOT IN ('STORAGE','RECEIVING'))
                OR (p.delta > 0 AND (p.location_id <> doc.vault_location_id OR p.sample_id IS DISTINCT FROM source)))
        ) THEN
            RAISE EXCEPTION 'Sample must enter its assigned vault from accepted receipt stock';
        END IF;
    ELSIF operation IN ('LOAN','LOAN_RETURN') THEN
        SELECT sl.*, sr.vault_location_id, sr.warehouse_id, sr.status AS sample_status
        INTO STRICT doc FROM sample_loans sl JOIN sample_records sr ON sr.id = sl.sample_id WHERE sl.id = source;
        IF operation = 'LOAN' THEN
            SELECT coalesce(sum(e.delta), 0) INTO expected FROM effective_postings p
            JOIN stock_ledger e ON p.id = e.posting_id WHERE p.loan_id = source AND p.kind = 'LOAN' AND e.delta > 0;
        END IF;
        IF doc.status <> 'RELEASED' OR doc.sample_status <> 'RELEASED'
           OR (operation = 'LOAN' AND expected > doc.qty) OR EXISTS (
               SELECT FROM posting_lines p WHERE p.posting_id = posting
               AND (p.sample_id IS DISTINCT FROM doc.sample_id OR p.warehouse_id <> doc.warehouse_id
                   OR CASE WHEN (p.delta > 0) = (operation = 'LOAN') THEN p.loan_id IS DISTINCT FROM source
                           ELSE p.location_id <> doc.vault_location_id END)
           ) THEN
            RAISE EXCEPTION 'Loan movement does not match sample custody';
        END IF;
    END IF;

    IF operation IN ('QC','PUTAWAY','DISPATCH','ADJUST','COUNT','SAMPLE','PICK','SHIP') AND EXISTS (
        SELECT FROM effective_postings p JOIN stock_postings current_posting ON current_posting.id = posting
        WHERE p.id <> posting AND p.kind = operation AND
            (p.qc_id, p.putaway_id, p.dispatch_line_id, p.adjustment_id, p.observation_id,
             p.sample_id, p.pick_id, p.package_item_id) IS NOT DISTINCT FROM
            (current_posting.qc_id, current_posting.putaway_id, current_posting.dispatch_line_id,
             current_posting.adjustment_id, current_posting.observation_id, current_posting.sample_id,
             current_posting.pick_id, current_posting.package_item_id)
    ) THEN
        RAISE EXCEPTION 'Workflow detail already posted' USING ERRCODE = '23505';
    END IF;
END
$$
-- next
CREATE FUNCTION wms.reverse_stock(k text, actor bigint, original_id bigint)
RETURNS bigint LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    original stock_postings%ROWTYPE;
    inverse jsonb;
    correction bigint;
BEGIN
    SELECT * INTO STRICT original FROM stock_postings WHERE id = original_id FOR UPDATE;
    IF original.kind = 'REVERSE' OR EXISTS (
        SELECT FROM stock_postings WHERE reversal_of = original_id
    ) THEN
        RAISE EXCEPTION 'Posting is already reversed or is itself a correction';
    END IF;
    SELECT jsonb_agg(jsonb_build_object('position_id', position_id, 'qty', -delta) ORDER BY line_no)
        INTO inverse FROM stock_ledger WHERE posting_id = original_id;
    PERFORM lock_stock_legs(inverse);
    IF original.kind = 'RECEIPT' AND EXISTS (
        SELECT FROM posting_lines old_line JOIN posting_lines later ON later.layer_id = old_line.layer_id
        JOIN effective_postings active ON active.id = later.posting_id
        WHERE old_line.posting_id = original_id AND old_line.delta > 0 AND later.posting_id > original_id
    ) THEN
        RAISE EXCEPTION 'Reverse later movements on receipt stock first';
    END IF;
    PERFORM unwind_fulfillment(original, true);
    correction := apply_stock(k, actor, 'REVERSE', original_id, inverse);
    PERFORM unwind_fulfillment(original, false);
    RETURN correction;
END
$$
-- next
CREATE VIEW wms.receipt_progress AS
SELECT r.id AS receipt_line_id, r.qty AS planned,
       coalesce((SELECT sum(e.delta) FROM wms.effective_postings p
                 JOIN wms.stock_ledger e ON p.id = e.posting_id
                 WHERE p.receipt_line_id = r.id AND e.delta > 0), 0) AS received,
       coalesce((SELECT sum(e.delta) FROM wms.effective_postings p JOIN wms.qc_decisions q ON q.id = p.qc_id
                 JOIN wms.stock_ledger e ON p.id = e.posting_id
                 WHERE q.receipt_line_id = r.id AND q.disposition = 'ACCEPT' AND e.delta > 0), 0) AS qc_accepted,
       coalesce((SELECT sum(e.delta) FROM wms.effective_postings p JOIN wms.putaway_tasks t ON t.id = p.putaway_id
                 JOIN wms.stock_ledger e ON p.id = e.posting_id
                 WHERE t.receipt_line_id = r.id AND e.delta > 0), 0) AS put_away
FROM wms.receipt_lines r
-- next
CREATE VIEW wms.transfer_progress AS
SELECT d.id AS dispatch_line_id, d.qty AS planned,
       coalesce((SELECT sum(e.delta) FROM wms.effective_postings p JOIN wms.stock_ledger e ON e.posting_id = p.id
                 WHERE p.dispatch_line_id = d.id AND e.delta > 0), 0) AS dispatched,
       coalesce((SELECT sum(b.on_hand) FROM wms.stock_balances b WHERE b.dispatch_line_id = d.id), 0) AS in_transit
FROM wms.dispatch_lines d
