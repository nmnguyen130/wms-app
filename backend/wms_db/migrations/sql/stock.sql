CREATE FUNCTION wms.begin_request(k text, operation text, actor bigint, payload jsonb)
RETURNS jsonb LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    previous posting_requests%ROWTYPE;
BEGIN
    PERFORM pg_advisory_xact_lock_shared(81400);
    IF k IS NULL OR length(k) NOT BETWEEN 1 AND 200 OR payload IS NULL
       OR NOT EXISTS (SELECT FROM users WHERE id = actor AND deleted_at IS NULL) THEN
        RAISE EXCEPTION 'Invalid request key, payload or actor' USING ERRCODE = '23514';
    END IF;
    INSERT INTO posting_requests(request_key, kind, actor_id, input)
        VALUES (k, operation, actor, payload) ON CONFLICT DO NOTHING;
    IF FOUND THEN
        RETURN NULL;
    END IF;
    SELECT * INTO STRICT previous FROM posting_requests WHERE request_key = k;
    IF (previous.kind, previous.actor_id, previous.input)
        IS DISTINCT FROM (operation, actor, payload) THEN
        RAISE EXCEPTION 'Request key already used for different input' USING ERRCODE = '23505';
    END IF;
    IF previous.result IS NULL THEN
        RAISE EXCEPTION 'Request is already in progress';
    END IF;
    RETURN previous.result;
END
$$
-- next
CREATE FUNCTION wms.finish_request(k text, entity_name text, entity_key bigint, output jsonb)
RETURNS jsonb LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
BEGIN
    UPDATE posting_requests SET result = output WHERE request_key = k;
    INSERT INTO audit_log(actor_id, action, entity, entity_id, request_id, changes)
        SELECT actor_id, kind, entity_name, entity_key::text, request_key,
               jsonb_build_object('input', input, 'result', output)
        FROM posting_requests WHERE request_key = k;
    RETURN output;
END
$$
-- next
CREATE FUNCTION wms.lock_stock(warehouse bigint, sku bigint) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock_shared(81400);
    INSERT INTO warehouse_skus(warehouse_id, sku_id) VALUES (warehouse, sku) ON CONFLICT DO NOTHING;
    PERFORM 1 FROM warehouse_skus WHERE warehouse_id = warehouse AND sku_id = sku FOR UPDATE;
END
$$
-- next
CREATE FUNCTION wms.base_amount(entered numeric, factor numeric, whole boolean)
RETURNS numeric LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    converted numeric := entered * factor;
BEGIN
    IF converted IS NULL OR NOT (abs(converted) > 0 AND abs(converted) < 1e18::numeric)
       OR converted <> round(converted, 6) OR (whole AND converted <> trunc(converted)) THEN
        RAISE EXCEPTION 'Quantity cannot be represented exactly in base units' USING ERRCODE = '23514';
    END IF;
    RETURN converted;
END
$$
-- next
CREATE FUNCTION wms.position_for(spec jsonb, operation text, source bigint)
RETURNS bigint LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    original stock_balances%ROWTYPE;
    dest locations%ROWTYPE;
    product skus%ROWTYPE;
    lot bigint;
    serial bigint;
    lpn bigint;
    layer bigint;
    dispatch bigint;
    sample bigint;
    loan bigint;
    receipt_line bigint;
    disposition text;
    result_id bigint;
BEGIN
    IF spec ? 'position_id' THEN
        SELECT id INTO STRICT result_id FROM stock_balances WHERE id = (spec->>'position_id')::bigint;
        IF (spec->>'qty')::numeric > 0 AND operation <> 'REVERSE' THEN
            RAISE EXCEPTION 'Credit legs must describe their destination';
        END IF;
        IF (spec->>'qty')::numeric > 0 AND NOT EXISTS (
            SELECT FROM stock_balances b JOIN locations l ON l.id = b.location_id
            JOIN zones z ON z.id = l.zone_id JOIN warehouses w ON w.id = b.warehouse_id
            JOIN skus s ON s.id = b.sku_id LEFT JOIN license_plates p ON p.id = b.lpn_id
            WHERE b.id = result_id AND l.can_store AND l.status = 'ACTIVE' AND l.deleted_at IS NULL
              AND z.deleted_at IS NULL AND w.deleted_at IS NULL AND s.deleted_at IS NULL
              AND p.deleted_at IS NULL
        ) THEN
            RAISE EXCEPTION 'Reversal destination or SKU is unavailable';
        END IF;
        RETURN result_id;
    END IF;
    IF (spec->>'qty')::numeric <= 0 THEN
        RAISE EXCEPTION 'Debit legs require a position ID';
    END IF;
    IF spec ? 'copy_position_id' THEN
        SELECT * INTO STRICT original FROM stock_balances WHERE id = (spec->>'copy_position_id')::bigint;
        IF operation IN ('ADJUST','COUNT') OR (operation = 'RECEIPT' AND original.dispatch_line_id IS NULL) THEN
            RAISE EXCEPTION 'New external stock requires a new receipt layer';
        END IF;
    END IF;
    SELECT * INTO STRICT dest FROM locations WHERE id = (spec->>'location_id')::bigint;
    SELECT * INTO STRICT product FROM skus WHERE id = coalesce(original.sku_id, (spec->>'sku_id')::bigint);
    lot := coalesce(original.lot_id, (spec->>'lot_id')::bigint);
    serial := coalesce(original.serial_id, (spec->>'serial_id')::bigint);
    lpn := CASE WHEN spec ? 'lpn_id' THEN (spec->>'lpn_id')::bigint ELSE original.lpn_id END;
    disposition := coalesce(spec->>'stock_status', original.stock_status, 'AVAILABLE');
    IF (lot IS NOT NULL) <> (product.tracking IN ('LOT','LOT_SERIAL'))
       OR (serial IS NOT NULL) <> (product.tracking IN ('SERIAL','LOT_SERIAL'))
       OR (serial IS NOT NULL AND NOT EXISTS (
           SELECT FROM serials WHERE id = serial AND sku_id = product.id AND lot_id IS NOT DISTINCT FROM lot))
       OR (product.rotation = 'FEFO' AND NOT EXISTS (
           SELECT FROM lots WHERE id = lot AND sku_id = product.id AND expires_on IS NOT NULL)) THEN
        RAISE EXCEPTION 'Tracking dimensions disagree with SKU %', product.id USING ERRCODE = '23514';
    END IF;
    IF lpn IS NOT NULL AND NOT EXISTS (SELECT FROM license_plates WHERE id = lpn AND deleted_at IS NULL) THEN
        RAISE EXCEPTION 'LPN is retired or absent';
    END IF;
    IF NOT dest.can_store OR dest.status <> 'ACTIVE' OR dest.deleted_at IS NOT NULL
       OR product.deleted_at IS NOT NULL
       OR NOT EXISTS (SELECT FROM warehouses WHERE id = dest.warehouse_id AND deleted_at IS NULL)
       OR NOT EXISTS (SELECT FROM zones WHERE id = dest.zone_id AND deleted_at IS NULL) THEN
        RAISE EXCEPTION 'Destination or SKU is unavailable';
    END IF;
    layer := original.layer_id;
    IF layer IS NULL THEN
        IF operation NOT IN ('RECEIPT','ADJUST','COUNT') THEN
            RAISE EXCEPTION 'Internal stock must retain its receipt layer';
        END IF;
        INSERT INTO receipt_layers(sku_id, receipt_line_id)
            VALUES (product.id, CASE WHEN operation = 'RECEIPT' THEN source END)
            RETURNING id INTO layer;
    END IF;
    dispatch := CASE WHEN operation = 'DISPATCH' THEN source END;
    sample := CASE WHEN operation = 'SAMPLE' THEN source ELSE original.sample_id END;
    loan := CASE WHEN operation = 'LOAN' THEN source END;
    receipt_line := CASE WHEN operation = 'RECEIPT' THEN source ELSE original.receipt_line_id END;
    IF (dest.kind = 'TRANSIT') <> (dispatch IS NOT NULL)
       OR (dest.kind = 'LOAN') <> (loan IS NOT NULL)
       OR (dest.kind IN ('SAMPLE','LOAN')) <> (sample IS NOT NULL) THEN
        RAISE EXCEPTION 'Custody does not match destination type' USING ERRCODE = '23514';
    END IF;
    INSERT INTO stock_balances(warehouse_id, location_id, sku_id, lot_id, serial_id, lpn_id,
                               stock_status, layer_id, dispatch_line_id, sample_id, loan_id, receipt_line_id)
    VALUES (dest.warehouse_id, dest.id, product.id, lot, serial, lpn,
            disposition, layer, dispatch, sample, loan, receipt_line)
    ON CONFLICT ON CONSTRAINT uq_stock_position DO NOTHING RETURNING id INTO result_id;
    IF result_id IS NULL THEN
        SELECT id INTO STRICT result_id FROM stock_balances
        WHERE warehouse_id = dest.warehouse_id AND location_id = dest.id AND sku_id = product.id
          AND lot_id IS NOT DISTINCT FROM lot AND serial_id IS NOT DISTINCT FROM serial
          AND lpn_id IS NOT DISTINCT FROM lpn AND stock_status = disposition AND layer_id = layer
          AND dispatch_line_id IS NOT DISTINCT FROM dispatch AND sample_id IS NOT DISTINCT FROM sample
          AND loan_id IS NOT DISTINCT FROM loan AND receipt_line_id IS NOT DISTINCT FROM receipt_line;
    END IF;
    RETURN result_id;
END
$$
-- next
CREATE VIEW wms.posting_lines AS
SELECT e.posting_id, e.line_no, e.delta, b.*, l.kind AS location_kind
FROM wms.stock_ledger e JOIN wms.stock_balances b ON b.id = e.position_id
JOIN wms.locations l ON l.id = b.location_id
-- next
CREATE FUNCTION wms.lock_stock_legs(legs jsonb) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    entry record;
BEGIN
    IF jsonb_typeof(legs) IS DISTINCT FROM 'array' OR jsonb_array_length(legs) = 0 THEN
        RAISE EXCEPTION 'Posting requires stock legs';
    END IF;
    IF EXISTS (
        SELECT FROM jsonb_array_elements(legs) AS x(value)
        WHERE jsonb_typeof(value) IS DISTINCT FROM 'object'
            OR jsonb_typeof(value->'qty') IS DISTINCT FROM 'number'
            OR (value ? 'position_id' AND value - ARRAY['position_id','qty','uom','allocation_id'] <> '{}'::jsonb)
            OR (NOT value ? 'position_id' AND (
                value->>'location_id' IS NULL
                OR num_nonnulls(value->>'copy_position_id', value->>'sku_id') <> 1
                OR value - ARRAY['copy_position_id','location_id','sku_id','qty','uom',
                                 'lot_id','serial_id','lpn_id','stock_status'] <> '{}'::jsonb
            ))
    ) THEN
        RAISE EXCEPTION 'Invalid stock leg fields';
    END IF;
    PERFORM pg_advisory_xact_lock_shared(81400);
    -- LPN trees can span dispatch and warehouse scopes. Stock without an LPN bypasses this lock.
    IF EXISTS (
        SELECT FROM jsonb_array_elements(legs) AS x(value)
        LEFT JOIN stock_balances b ON b.id = coalesce((x.value->>'position_id')::bigint,
                                                      (x.value->>'copy_position_id')::bigint)
        WHERE b.lpn_id IS NOT NULL OR x.value->>'lpn_id' IS NOT NULL
    ) THEN
        PERFORM pg_advisory_xact_lock(81401);
    END IF;
    FOR entry IN
        SELECT DISTINCT coalesce(l.warehouse_id, b.warehouse_id) AS warehouse_id,
                        coalesce(b.sku_id, (x.value->>'sku_id')::bigint) AS sku_id
        FROM jsonb_array_elements(legs) AS x(value)
        LEFT JOIN stock_balances b ON b.id = coalesce((x.value->>'position_id')::bigint,
                                                      (x.value->>'copy_position_id')::bigint)
        LEFT JOIN locations l ON l.id = (x.value->>'location_id')::bigint
        ORDER BY 1, 2
    LOOP
        PERFORM lock_stock(entry.warehouse_id, entry.sku_id);
    END LOOP;
    PERFORM 1 FROM locations WHERE id IN (
        SELECT coalesce((x.value->>'location_id')::bigint, b.location_id)
        FROM jsonb_array_elements(legs) AS x(value)
        LEFT JOIN stock_balances b ON b.id = (x.value->>'position_id')::bigint
    ) ORDER BY id FOR NO KEY UPDATE;
END
$$
-- next
CREATE FUNCTION wms.apply_stock(k text, actor bigint, operation text, source bigint, legs jsonb)
RETURNS bigint LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    spec jsonb;
    product skus%ROWTYPE;
    position bigint;
    posting bigint;
    line_no integer := 0;
    entered numeric;
    factor numeric;
    unit text;
    delta numeric;
    source_fields jsonb;
BEGIN
    PERFORM lock_stock_legs(legs);

    source_fields := jsonb_build_object(
        'receipt_line_id', CASE WHEN operation = 'RECEIPT' THEN source END,
        'qc_id', CASE WHEN operation = 'QC' THEN source END,
        'putaway_id', CASE WHEN operation = 'PUTAWAY' THEN source END,
        'pick_id', CASE WHEN operation = 'PICK' THEN source END,
        'package_item_id', CASE WHEN operation = 'SHIP' THEN source END,
        'dispatch_line_id', CASE WHEN operation = 'DISPATCH' THEN source END,
        'adjustment_id', CASE WHEN operation = 'ADJUST' THEN source END,
        'observation_id', CASE WHEN operation = 'COUNT' THEN source END,
        'sample_id', CASE WHEN operation = 'SAMPLE' THEN source END,
        'loan_id', CASE WHEN operation IN ('LOAN','LOAN_RETURN') THEN source END,
        'reversal_of', CASE WHEN operation = 'REVERSE' THEN source END
    );
    INSERT INTO stock_postings(request_key, actor_id, kind, receipt_line_id, qc_id, putaway_id,
        pick_id, package_item_id, dispatch_line_id, adjustment_id, observation_id, sample_id, loan_id, reversal_of)
    SELECT k, actor, operation, s.receipt_line_id, s.qc_id, s.putaway_id, s.pick_id, s.package_item_id,
        s.dispatch_line_id, s.adjustment_id, s.observation_id, s.sample_id, s.loan_id, s.reversal_of
    FROM jsonb_populate_record(NULL::stock_postings, source_fields) s RETURNING id INTO posting;
    IF operation = 'DISPATCH' THEN
        INSERT INTO dispatch_allocations(posting_id, allocation_id)
        SELECT posting, (value->>'allocation_id')::bigint FROM jsonb_array_elements(legs)
        WHERE (value->>'qty')::numeric < 0;
    END IF;

    FOR spec IN SELECT value FROM jsonb_array_elements(legs) ORDER BY (value->>'qty')::numeric
    LOOP
        position := position_for(spec, operation, source);
        SELECT s.* INTO STRICT product FROM skus s JOIN stock_balances b ON s.id = b.sku_id WHERE b.id = position;
        entered := (spec->>'qty')::numeric;
        unit := coalesce(spec->>'uom', product.base_uom);
        factor := 1;
        IF unit <> product.base_uom THEN
            SELECT u.factor INTO STRICT factor FROM sku_uoms u
                WHERE u.sku_id = product.id AND u.uom_code = unit AND u.deleted_at IS NULL;
        END IF;
        delta := base_amount(entered, factor, product.discrete);
        UPDATE stock_balances SET on_hand = on_hand + delta WHERE id = position;
        line_no := line_no + 1;
        INSERT INTO stock_ledger(posting_id, line_no, position_id, delta, entered_qty, entered_uom, conversion)
            VALUES (posting, line_no, position, delta, abs(entered), unit, factor);
    END LOOP;
    IF EXISTS (
        SELECT FROM stock_balances b JOIN locations l ON l.id = b.location_id
        WHERE b.on_hand > 0 AND l.id IN (SELECT location_id FROM posting_lines WHERE posting_id = posting)
        GROUP BY l.id
        HAVING (NOT bool_and(l.mixed_skus) AND count(DISTINCT b.sku_id) > 1)
            OR (NOT bool_and(l.mixed_lots) AND
                count(DISTINCT b.lot_id) + CASE WHEN bool_or(b.lot_id IS NULL) THEN 1 ELSE 0 END > 1)
    ) THEN
        RAISE EXCEPTION 'Location mixing rule violated' USING ERRCODE = '23514';
    END IF;
    IF EXISTS (SELECT FROM posting_lines WHERE posting_id = posting AND lpn_id IS NOT NULL) AND EXISTS (
        WITH RECURSIVE ancestors AS (
            SELECT lpn_id AS id, location_id FROM stock_balances WHERE on_hand > 0 AND lpn_id IS NOT NULL
            UNION
            SELECT p.parent_id, a.location_id FROM ancestors a JOIN license_plates p ON p.id = a.id
            WHERE p.parent_id IS NOT NULL
        )
        SELECT FROM ancestors GROUP BY id HAVING count(*) > 1
    ) THEN
        RAISE EXCEPTION 'Full LPN tree must remain co-located' USING ERRCODE = '23514';
    END IF;
    RETURN posting;
END
$$
-- next
CREATE FUNCTION wms.reject_history_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = '55000';
END
$$
-- next
CREATE FUNCTION wms.preserve_position_key() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
BEGIN
    IF to_jsonb(NEW) - ARRAY['on_hand','committed']
       IS DISTINCT FROM to_jsonb(OLD) - ARRAY['on_hand','committed'] THEN
        RAISE EXCEPTION 'Stock position dimensions are immutable' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$$
-- next
CREATE TRIGGER preserve_position_key BEFORE UPDATE ON wms.stock_balances
FOR EACH ROW EXECUTE FUNCTION wms.preserve_position_key()
-- next
CREATE TRIGGER preserve_positions BEFORE DELETE OR TRUNCATE ON wms.stock_balances
FOR EACH STATEMENT EXECUTE FUNCTION wms.reject_history_change()
-- next
CREATE TRIGGER immutable_postings BEFORE UPDATE OR DELETE OR TRUNCATE ON wms.stock_postings
FOR EACH STATEMENT EXECUTE FUNCTION wms.reject_history_change()
-- next
CREATE TRIGGER immutable_ledger BEFORE UPDATE OR DELETE OR TRUNCATE ON wms.stock_ledger
FOR EACH STATEMENT EXECUTE FUNCTION wms.reject_history_change()
-- next
CREATE TRIGGER immutable_dispatch_allocations BEFORE UPDATE OR DELETE OR TRUNCATE ON wms.dispatch_allocations
FOR EACH STATEMENT EXECUTE FUNCTION wms.reject_history_change()
-- next
CREATE TRIGGER immutable_layers BEFORE UPDATE OR DELETE OR TRUNCATE ON wms.receipt_layers
FOR EACH STATEMENT EXECUTE FUNCTION wms.reject_history_change()
-- next
CREATE TRIGGER immutable_audit BEFORE UPDATE OR DELETE OR TRUNCATE ON wms.audit_log
FOR EACH STATEMENT EXECUTE FUNCTION wms.reject_history_change()
-- next
CREATE VIEW wms.stock_reconciliation AS
SELECT b.id AS position_id, b.on_hand, coalesce(sum(e.delta), 0) AS ledger_qty
FROM wms.stock_balances b LEFT JOIN wms.stock_ledger e ON e.position_id = b.id
GROUP BY b.id HAVING b.on_hand <> coalesce(sum(e.delta), 0)
