CREATE VIEW wms.allocatable_stock AS
SELECT b.*, r.received_at, lot.expires_on, s.rotation
FROM wms.stock_balances b JOIN wms.receipt_layers r ON r.id = b.layer_id
JOIN wms.locations l ON l.id = b.location_id JOIN wms.zones z ON z.id = l.zone_id
JOIN wms.warehouses w ON w.id = b.warehouse_id JOIN wms.skus s ON s.id = b.sku_id
LEFT JOIN wms.lots lot ON lot.id = b.lot_id
WHERE b.stock_status = 'AVAILABLE' AND b.on_hand > 0 AND l.kind = 'STORAGE'
  AND l.status = 'ACTIVE' AND l.can_store AND l.deleted_at IS NULL AND z.deleted_at IS NULL
  AND w.deleted_at IS NULL AND s.deleted_at IS NULL
  AND (lot.expires_on IS NULL OR lot.expires_on >= (statement_timestamp() AT TIME ZONE w.timezone)::date)
-- next
CREATE VIEW wms.reservation_progress AS
SELECT r.*, coalesce(a.physical, 0) AS physical,
       r.qty - r.fulfilled - r.released - coalesce(a.physical, 0) AS unallocated
FROM wms.stock_reservations r LEFT JOIN LATERAL (
    SELECT sum(qty) AS physical FROM wms.allocations
    WHERE reservation_id = r.id AND status IN ('ALLOCATED','STAGED')
) a ON true
-- next
CREATE VIEW wms.available_to_promise AS
SELECT ws.warehouse_id, ws.sku_id,
       coalesce((
           SELECT sum(b.on_hand - b.committed) FROM wms.allocatable_stock b
           WHERE (b.warehouse_id,b.sku_id) = (ws.warehouse_id,ws.sku_id)
       ), 0) - coalesce((
           SELECT sum(r.unallocated) FROM wms.reservation_progress r
           WHERE (r.warehouse_id,r.sku_id) = (ws.warehouse_id,ws.sku_id)
       ), 0) AS qty
FROM wms.warehouse_skus ws
-- next
CREATE FUNCTION wms.guard_available_stock(posting bigint) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
BEGIN
    IF EXISTS (
        SELECT FROM posting_lines p JOIN available_to_promise a USING (warehouse_id, sku_id)
        JOIN locations l ON l.id = p.location_id JOIN zones z ON z.id = l.zone_id
        JOIN warehouses w ON w.id = p.warehouse_id LEFT JOIN lots lot ON lot.id = p.lot_id
        WHERE p.posting_id = posting AND a.qty < 0 AND p.stock_status = 'AVAILABLE'
          AND l.kind = 'STORAGE' AND l.can_store AND l.status = 'ACTIVE' AND l.deleted_at IS NULL
          AND z.deleted_at IS NULL AND w.deleted_at IS NULL
          AND (lot.expires_on IS NULL OR lot.expires_on >= (statement_timestamp() AT TIME ZONE w.timezone)::date)
        GROUP BY p.warehouse_id, p.sku_id HAVING sum(p.delta) < 0
    ) THEN
        RAISE EXCEPTION 'Movement would take stock promised to open demand';
    END IF;
END
$$
-- next
CREATE FUNCTION wms.lock_reservation(reservation bigint) RETURNS wms.stock_reservations
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    r stock_reservations%ROWTYPE;
BEGIN
    SELECT * INTO STRICT r FROM stock_reservations WHERE id = reservation;
    PERFORM lock_stock(r.warehouse_id, r.sku_id);
    SELECT * INTO STRICT r FROM stock_reservations WHERE id = reservation FOR UPDATE;
    RETURN r;
END
$$
-- next
CREATE FUNCTION wms.reserve_stock(k text, actor bigint, sales bigint, transfer bigint, amount numeric,
                                  expiry timestamptz DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    replay jsonb;
    doc record;
    already numeric;
    available numeric;
    reservation bigint;
BEGIN
    replay := begin_request(k, 'RESERVE', actor, jsonb_build_array(sales, transfer, amount, expiry));
    IF replay IS NOT NULL THEN RETURN replay; END IF;
    IF num_nonnulls(sales, transfer) <> 1 OR amount <= 0
       OR (expiry IS NOT NULL AND expiry <= statement_timestamp()) THEN
        RAISE EXCEPTION 'Reservation requires one open demand line, positive quantity and future expiry';
    END IF;
    IF sales IS NOT NULL THEN
        SELECT l.warehouse_id, l.sku_id, l.qty, o.status INTO STRICT doc
        FROM sales_order_lines l JOIN sales_orders o ON o.id = l.order_id WHERE l.id = sales;
    ELSE
        SELECT l.warehouse_id, l.sku_id, l.qty, o.status INTO STRICT doc
        FROM transfer_lines l JOIN transfers o ON o.id = l.transfer_id WHERE l.id = transfer;
    END IF;
    PERFORM lock_stock(doc.warehouse_id, doc.sku_id);
    PERFORM base_amount(amount, 1, (SELECT discrete FROM skus WHERE id = doc.sku_id));
    SELECT coalesce(sum(r.qty - r.released), 0) INTO already FROM stock_reservations r
    WHERE r.sales_line_id = sales OR r.transfer_line_id = transfer;
    SELECT p.qty INTO available FROM available_to_promise p
        WHERE (p.warehouse_id,p.sku_id) = (doc.warehouse_id,doc.sku_id);
    IF doc.status <> 'RELEASED' OR amount + already > doc.qty OR amount > available THEN
        RAISE EXCEPTION 'Demand is closed or quantity exceeds remaining demand or available stock';
    END IF;
    INSERT INTO stock_reservations(warehouse_id, sku_id, sales_line_id, transfer_line_id, qty, expires_at)
        VALUES (doc.warehouse_id, doc.sku_id, sales, transfer, amount, expiry) RETURNING id INTO reservation;
    RETURN finish_request(k, 'reservation', reservation, jsonb_build_object('reservation_id', reservation));
END
$$
-- next
CREATE FUNCTION wms.allocate_stock(k text, actor bigint, reservation bigint, amount numeric)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    replay jsonb;
    r stock_reservations%ROWTYPE;
    candidate record;
    remaining numeric := amount;
    portion numeric;
    allocation bigint;
    ids bigint[] := '{}';
BEGIN
    replay := begin_request(k, 'ALLOCATE', actor, jsonb_build_array(reservation, amount));
    IF replay IS NOT NULL THEN RETURN replay; END IF;
    r := lock_reservation(reservation);
    PERFORM base_amount(amount, 1, (SELECT discrete FROM skus WHERE id = r.sku_id));
    IF amount <= 0 OR amount > (SELECT unallocated FROM reservation_progress WHERE id = r.id)
       OR r.expires_at <= statement_timestamp() THEN
        RAISE EXCEPTION 'Reservation expired or allocation exceeds its open quantity';
    END IF;
    FOR candidate IN
        SELECT * FROM allocatable_stock
        WHERE warehouse_id = r.warehouse_id AND sku_id = r.sku_id AND on_hand > committed
        ORDER BY CASE WHEN rotation = 'FEFO' THEN expires_on END NULLS LAST, received_at, layer_id, id
    LOOP
        portion := least(remaining, candidate.on_hand - candidate.committed);
        UPDATE stock_balances SET committed = committed + portion WHERE id = candidate.id;
        INSERT INTO allocations(reservation_id, position_id, origin_position_id, warehouse_id, sku_id, qty)
        VALUES (r.id, candidate.id, candidate.id, r.warehouse_id, r.sku_id, portion) RETURNING id INTO allocation;
        ids := array_append(ids, allocation);
        remaining := remaining - portion;
        EXIT WHEN remaining = 0;
    END LOOP;
    IF remaining <> 0 THEN
        RAISE EXCEPTION 'Eligible stock cannot satisfy this allocation';
    END IF;
    RETURN finish_request(k, 'reservation', reservation, jsonb_build_object('allocation_ids', ids));
END
$$
-- next
CREATE FUNCTION wms.release_stock(k text, actor bigint, reservation bigint, expired_only boolean DEFAULT false)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    replay jsonb;
    r stock_reservations%ROWTYPE;
    a allocations%ROWTYPE;
    amount numeric;
BEGIN
    replay := begin_request(k, 'RELEASE', actor, jsonb_build_array(reservation, expired_only));
    IF replay IS NOT NULL THEN RETURN replay; END IF;
    r := lock_reservation(reservation);
    IF expired_only AND (r.expires_at IS NULL OR r.expires_at > statement_timestamp()) THEN
        RAISE EXCEPTION 'Reservation has not expired';
    END IF;
    FOR a IN SELECT * FROM allocations WHERE reservation_id = r.id AND status = 'ALLOCATED' ORDER BY id
    LOOP
        UPDATE stock_balances SET committed = committed - a.qty WHERE id = a.position_id;
        UPDATE allocations SET status = 'RELEASED' WHERE id = a.id;
    END LOOP;
    SELECT unallocated INTO amount FROM reservation_progress WHERE id = r.id;
    UPDATE stock_reservations SET released = released + amount WHERE id = r.id;
    RETURN finish_request(k, 'reservation', reservation, jsonb_build_object('released_qty', amount));
END
$$
-- next
CREATE FUNCTION wms.confirm_pick(k text, actor bigint, allocation bigint, staging bigint,
                                 picked numeric, wave bigint DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    replay jsonb;
    a allocations%ROWTYPE;
    r stock_reservations%ROWTYPE;
    detail record;
    pick bigint;
    staged bigint;
    target bigint;
    posting bigint;
BEGIN
    replay := begin_request(k, 'PICK', actor, jsonb_build_array(allocation, staging, picked, wave));
    IF replay IS NOT NULL THEN RETURN replay; END IF;
    PERFORM pg_advisory_xact_lock_shared(81400);
    SELECT * INTO STRICT a FROM allocations WHERE id = allocation;
    IF EXISTS (SELECT FROM stock_balances WHERE id = a.position_id AND lpn_id IS NOT NULL) THEN
        PERFORM pg_advisory_xact_lock(81401);
    END IF;
    r := lock_reservation(a.reservation_id);
    SELECT * INTO STRICT a FROM allocations WHERE id = allocation;
    SELECT l.order_id, o.status INTO STRICT detail FROM sales_order_lines l
        JOIN sales_orders o ON o.id = l.order_id WHERE l.id = r.sales_line_id;
    IF a.status <> 'ALLOCATED' OR detail.status <> 'RELEASED'
       OR r.expires_at <= statement_timestamp() OR picked IS NULL OR picked < 0 OR picked > a.qty
       OR NOT EXISTS (SELECT FROM allocatable_stock WHERE id = a.position_id)
       OR NOT EXISTS (SELECT FROM locations WHERE id = staging AND warehouse_id = r.warehouse_id AND kind = 'STAGING')
       OR (wave IS NOT NULL AND NOT EXISTS (SELECT FROM waves WHERE id = wave AND status = 'RELEASED')) THEN
        RAISE EXCEPTION 'Pick requires active eligible sales stock and local staging';
    END IF;
    UPDATE stock_balances SET committed = committed - a.qty WHERE id = a.position_id;
    UPDATE allocations SET status = CASE WHEN picked > 0 THEN 'CONSUMED' ELSE 'RELEASED' END WHERE id = a.id;
    IF picked = 0 THEN
        RETURN finish_request(k, 'allocation', a.id, jsonb_build_object('short_qty', a.qty));
    END IF;

    INSERT INTO pick_confirmations(allocation_id, wave_id, sales_line_id, sales_order_id,
                                   warehouse_id, sku_id, staging_location_id, qty)
    VALUES (a.id, wave, r.sales_line_id, detail.order_id, r.warehouse_id, r.sku_id, staging, picked)
    RETURNING id INTO pick;
    posting := apply_stock(k, actor, 'PICK', pick, jsonb_build_array(
        jsonb_build_object('position_id', a.position_id, 'qty', -picked),
        jsonb_build_object('copy_position_id', a.position_id, 'location_id', staging,
                           'qty', picked, 'lpn_id', NULL)
    ));
    PERFORM validate_posting(posting, 'PICK', pick);
    SELECT id INTO STRICT target FROM posting_lines WHERE posting_id = posting AND delta > 0;
    UPDATE stock_balances SET committed = committed + picked WHERE id = target;
    INSERT INTO allocations(reservation_id, position_id, origin_position_id, warehouse_id, sku_id, qty, status)
        VALUES (r.id, target, a.origin_position_id, r.warehouse_id, r.sku_id, picked, 'STAGED')
        RETURNING id INTO staged;
    UPDATE pick_confirmations SET staged_allocation_id = staged WHERE id = pick;
    RETURN finish_request(k, 'pick', pick,
        jsonb_build_object('pick_id', pick, 'posting_id', posting, 'short_qty', a.qty - picked));
END
$$
-- next
CREATE FUNCTION wms.pack_stock(k text, actor bigint, package bigint, pick bigint, amount numeric)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    replay jsonb;
    detail pick_confirmations%ROWTYPE;
    container packages%ROWTYPE;
    item bigint;
BEGIN
    replay := begin_request(k, 'PACK', actor, jsonb_build_array(package, pick, amount));
    IF replay IS NOT NULL THEN RETURN replay; END IF;
    SELECT * INTO STRICT detail FROM pick_confirmations WHERE id = pick;
    PERFORM lock_stock(detail.warehouse_id, detail.sku_id);
    SELECT * INTO STRICT container FROM packages WHERE id = package FOR UPDATE;
    PERFORM base_amount(amount, 1, (SELECT discrete FROM skus WHERE id = detail.sku_id));
    IF container.status <> 'OPEN' OR amount <= 0
       OR NOT EXISTS (SELECT FROM effective_postings WHERE pick_id = detail.id)
       OR amount + (SELECT coalesce(sum(pi.qty), 0) FROM package_items pi
                    JOIN packages p ON p.id = pi.package_id
                    WHERE pi.pick_id = pick AND p.status <> 'CANCELLED') > detail.qty THEN
        RAISE EXCEPTION 'Package is unavailable or packing exceeds pick quantity';
    END IF;
    INSERT INTO package_items(package_id, pick_id, sales_order_id, warehouse_id, qty)
    VALUES (package, pick, detail.sales_order_id, detail.warehouse_id, amount) RETURNING id INTO item;
    RETURN finish_request(k, 'package_item', item, jsonb_build_object('package_item_id', item));
END
$$
-- next
CREATE FUNCTION wms.ship_item(k text, actor bigint, item bigint)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    replay jsonb;
    data record;
    posting bigint;
BEGIN
    replay := begin_request(k, 'SHIP', actor, to_jsonb(item));
    IF replay IS NOT NULL THEN RETURN replay; END IF;
    SELECT a.id AS allocation_id, a.reservation_id, a.position_id, a.warehouse_id, a.sku_id
        INTO STRICT data FROM package_items i JOIN pick_confirmations p ON p.id = i.pick_id
        JOIN allocations a ON a.id = p.staged_allocation_id WHERE i.id = item;
    PERFORM lock_reservation(data.reservation_id);
    SELECT i.qty, a.id AS allocation_id, a.reservation_id, a.position_id, a.qty AS remainder,
           a.status AS allocation_status, pkg.status AS package_status, s.status AS shipment_status,
           ord.status AS order_status, s.staging_location_id, pc.staging_location_id AS picked_to
    INTO STRICT data FROM package_items i
        JOIN pick_confirmations pc ON pc.id = i.pick_id JOIN allocations a ON a.id = pc.staged_allocation_id
        JOIN packages pkg ON pkg.id = i.package_id JOIN shipments s ON s.id = pkg.shipment_id
        JOIN sales_orders ord ON ord.id = pkg.sales_order_id WHERE i.id = item;
    IF data.package_status <> 'PACKED' OR data.shipment_status <> 'RELEASED' OR data.order_status <> 'RELEASED'
       OR data.allocation_status <> 'STAGED' OR data.qty > data.remainder
       OR data.picked_to <> data.staging_location_id THEN
        RAISE EXCEPTION 'Shipment does not match packed and staged stock';
    END IF;
    UPDATE stock_balances SET committed = committed - data.qty WHERE id = data.position_id;
    UPDATE allocations SET qty = CASE WHEN data.qty < data.remainder THEN qty - data.qty ELSE qty END,
        status = CASE WHEN data.qty = data.remainder THEN 'CONSUMED' ELSE 'STAGED' END
    WHERE id = data.allocation_id;
    UPDATE stock_reservations SET fulfilled = fulfilled + data.qty WHERE id = data.reservation_id;
    posting := apply_stock(k, actor, 'SHIP', item,
        jsonb_build_array(jsonb_build_object('position_id', data.position_id, 'qty', -data.qty)));
    PERFORM validate_posting(posting, 'SHIP', item);
    RETURN finish_request(k, 'posting', posting, jsonb_build_object('posting_id', posting));
END
$$
-- next
CREATE FUNCTION wms.consume_dispatch_allocations(source bigint, legs jsonb) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    doc dispatch_lines%ROWTYPE;
    spec jsonb;
    a allocations%ROWTYPE;
    r stock_reservations%ROWTYPE;
BEGIN
    SELECT * INTO STRICT doc FROM dispatch_lines WHERE id = source;
    PERFORM lock_stock_legs(legs);
    FOR spec IN SELECT value FROM jsonb_array_elements(legs) WHERE (value->>'qty')::numeric < 0
    LOOP
        SELECT * INTO STRICT a FROM allocations WHERE id = (spec->>'allocation_id')::bigint;
        SELECT * INTO STRICT r FROM stock_reservations WHERE id = a.reservation_id;
        IF a.status <> 'ALLOCATED' OR r.transfer_line_id IS DISTINCT FROM doc.transfer_line_id
           OR a.position_id IS DISTINCT FROM (spec->>'position_id')::bigint
           OR spec ? 'uom' OR a.qty <> -(spec->>'qty')::numeric OR r.expires_at <= statement_timestamp()
           OR NOT EXISTS (SELECT FROM allocatable_stock WHERE id = a.position_id) THEN
            RAISE EXCEPTION 'Dispatch requires an eligible, whole transfer allocation in base units';
        END IF;
        UPDATE allocations SET status = 'CONSUMED' WHERE id = a.id;
        UPDATE stock_balances SET committed = committed - a.qty WHERE id = a.position_id;
        UPDATE stock_reservations SET fulfilled = fulfilled + a.qty WHERE id = r.id;
    END LOOP;
END
$$
-- next
CREATE FUNCTION wms.unwind_fulfillment(original wms.stock_postings, before_posting boolean)
RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    detail record;
    a allocations%ROWTYPE;
BEGIN
    IF original.kind = 'PICK' THEN
        SELECT p.*, s.reservation_id, s.position_id, s.origin_position_id, s.status AS allocation_status,
               s.qty AS staged_qty INTO STRICT detail
        FROM pick_confirmations p JOIN allocations s ON s.id = p.staged_allocation_id
        WHERE p.id = original.pick_id;
        IF before_posting THEN
            IF detail.allocation_status <> 'STAGED' OR detail.staged_qty <> detail.qty OR EXISTS (
                SELECT FROM package_items i JOIN packages b ON b.id = i.package_id
                WHERE i.pick_id = detail.id AND b.status <> 'CANCELLED'
            ) THEN
                RAISE EXCEPTION 'Unpack or reverse shipment before reversing the pick';
            END IF;
            UPDATE stock_balances SET committed = committed - detail.qty WHERE id = detail.position_id;
            UPDATE allocations SET status = 'RELEASED' WHERE id = detail.staged_allocation_id;
        ELSE
            UPDATE stock_balances SET committed = committed + detail.qty WHERE id = detail.origin_position_id;
            INSERT INTO allocations(reservation_id, position_id, origin_position_id, warehouse_id, sku_id, qty)
            VALUES (detail.reservation_id, detail.origin_position_id, detail.origin_position_id,
                    detail.warehouse_id, detail.sku_id, detail.qty);
        END IF;
    ELSIF original.kind = 'SHIP' THEN
        SELECT i.qty, p.staged_allocation_id, p.sales_line_id INTO STRICT detail
        FROM package_items i JOIN pick_confirmations p ON p.id = i.pick_id WHERE i.id = original.package_item_id;
        IF before_posting THEN
            PERFORM 1 FROM sales_order_lines WHERE id = detail.sales_line_id FOR UPDATE;
            IF EXISTS (
                SELECT FROM return_lines rl JOIN receipt_lines r ON r.return_line_id = rl.id
                JOIN effective_postings ep ON ep.receipt_line_id = r.id
                WHERE rl.sales_line_id = detail.sales_line_id
            ) THEN
                RAISE EXCEPTION 'Reverse linked returns before reversing shipment';
            END IF;
        ELSE
            SELECT * INTO STRICT a FROM allocations WHERE id = detail.staged_allocation_id;
            UPDATE stock_balances SET committed = committed + detail.qty WHERE id = a.position_id;
            UPDATE allocations SET qty = CASE WHEN a.status = 'STAGED' THEN a.qty ELSE 0 END + detail.qty,
                status = 'STAGED' WHERE id = a.id;
            UPDATE stock_reservations SET fulfilled = fulfilled - detail.qty WHERE id = a.reservation_id;
        END IF;
    ELSIF original.kind = 'DISPATCH' THEN
        IF before_posting THEN
            IF EXISTS (
                SELECT FROM effective_postings p JOIN receipt_lines r ON r.id = p.receipt_line_id
                WHERE r.dispatch_line_id = original.dispatch_line_id
            ) THEN
                RAISE EXCEPTION 'Reverse transfer receipts before reversing dispatch';
            END IF;
        ELSE
            FOR a IN SELECT allocated.* FROM dispatch_allocations d
                     JOIN allocations allocated ON allocated.id = d.allocation_id
                     WHERE d.posting_id = original.id
            LOOP
                UPDATE stock_balances SET committed = committed + a.qty WHERE id = a.position_id;
                UPDATE allocations SET status = 'ALLOCATED' WHERE id = a.id;
                UPDATE stock_reservations SET fulfilled = fulfilled - a.qty WHERE id = a.reservation_id;
            END LOOP;
        END IF;
    END IF;
END
$$
-- next
CREATE FUNCTION wms.post_stock(k text, actor bigint, operation text, source bigint, legs jsonb DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    replay jsonb;
    posting bigint;
BEGIN
    IF operation IS NULL OR operation NOT IN
        ('RECEIPT','QC','PUTAWAY','MOVE','DISPATCH','ADJUST','COUNT','SAMPLE','LOAN','LOAN_RETURN','REVERSE')
       OR (source IS NULL) <> (operation = 'MOVE') THEN
        RAISE EXCEPTION 'Unsupported stock operation or source';
    END IF;
    replay := begin_request(k, operation, actor, jsonb_build_array(source, legs));
    IF replay IS NOT NULL THEN RETURN replay; END IF;
    IF operation = 'REVERSE' THEN
        IF legs IS NOT NULL THEN RAISE EXCEPTION 'Reversal legs are derived from the ledger'; END IF;
        posting := reverse_stock(k, actor, source);
    ELSE
        IF operation = 'DISPATCH' THEN PERFORM consume_dispatch_allocations(source, legs); END IF;
        posting := apply_stock(k, actor, operation, source, legs);
        PERFORM validate_posting(posting, operation, source);
    END IF;
    IF operation NOT IN ('DISPATCH','RECEIPT') THEN
        PERFORM guard_available_stock(posting);
    END IF;
    RETURN finish_request(k, 'posting', posting, jsonb_build_object('posting_id', posting));
END
$$
