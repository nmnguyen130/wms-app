CREATE FUNCTION wms.serialize_configuration() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(81400);
    RETURN NULL;
END
$$
-- next
CREATE FUNCTION wms.guard_master_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    affected boolean := false;
BEGIN
    IF NEW.code IS DISTINCT FROM OLD.code THEN
        RAISE EXCEPTION 'Master business code is immutable';
    END IF;
    CASE TG_TABLE_NAME
        WHEN 'locations' THEN
            IF (NEW.kind, NEW.warehouse_id, NEW.zone_id)
                IS DISTINCT FROM (OLD.kind, OLD.warehouse_id, OLD.zone_id)
                AND EXISTS (SELECT FROM stock_balances WHERE location_id = OLD.id) THEN
                RAISE EXCEPTION 'Used stock location cannot change scope or kind';
            END IF;
            affected := EXISTS (SELECT FROM stock_balances WHERE location_id = OLD.id AND on_hand > 0)
                OR EXISTS (SELECT FROM locations WHERE parent_id = OLD.id AND deleted_at IS NULL)
                OR EXISTS (SELECT FROM receipts r WHERE r.receiving_location_id = OLD.id AND r.status = 'RELEASED')
                OR EXISTS (SELECT FROM putaway_tasks t WHERE t.destination_location_id = OLD.id AND t.status = 'RELEASED'
                           AND NOT EXISTS (SELECT FROM effective_postings p WHERE p.putaway_id = t.id))
                OR EXISTS (SELECT FROM shipments WHERE staging_location_id = OLD.id AND status = 'RELEASED')
                OR EXISTS (SELECT FROM cycle_counts WHERE location_id = OLD.id AND status = 'APPROVED')
                OR EXISTS (SELECT FROM adjustments a WHERE a.location_id = OLD.id AND a.status = 'APPROVED'
                           AND NOT EXISTS (SELECT FROM effective_postings p WHERE p.adjustment_id = a.id))
                OR EXISTS (SELECT FROM sample_records WHERE vault_location_id = OLD.id AND status = 'RELEASED')
                OR EXISTS (SELECT FROM dispatch_lines d JOIN transfer_lines t ON t.id = d.transfer_line_id
                           JOIN transfers o ON o.id = t.transfer_id
                           WHERE d.transit_location_id = OLD.id AND o.status = 'RELEASED');
            IF NOT NEW.can_store AND OLD.can_store AND affected THEN
                RAISE EXCEPTION 'Location with stock or open work cannot stop holding inventory';
            END IF;
            IF (NOT NEW.mixed_skus AND (SELECT count(DISTINCT sku_id) FROM stock_balances
                                       WHERE location_id = OLD.id AND on_hand > 0) > 1)
               OR (NOT NEW.mixed_lots AND (SELECT count(*) FROM (
                       SELECT DISTINCT lot_id FROM stock_balances WHERE location_id = OLD.id AND on_hand > 0
                   ) lots_in_bin) > 1) THEN
                RAISE EXCEPTION 'Location contents violate the new mixing policy';
            END IF;
        WHEN 'warehouses' THEN
            affected := EXISTS (SELECT FROM zones WHERE warehouse_id = OLD.id AND deleted_at IS NULL)
                OR EXISTS (SELECT FROM stock_balances WHERE warehouse_id = OLD.id AND on_hand > 0)
                OR EXISTS (SELECT FROM purchase_orders WHERE warehouse_id = OLD.id AND status IN ('DRAFT','RELEASED'))
                OR EXISTS (SELECT FROM sales_orders WHERE warehouse_id = OLD.id AND status IN ('DRAFT','RELEASED'))
                OR EXISTS (SELECT FROM return_orders WHERE warehouse_id = OLD.id AND status IN ('DRAFT','RELEASED'))
                OR EXISTS (SELECT FROM asns WHERE warehouse_id = OLD.id AND status IN ('DRAFT','RELEASED'))
                OR EXISTS (SELECT FROM transfers WHERE OLD.id IN (warehouse_id,destination_id) AND status IN ('DRAFT','RELEASED'));
        WHEN 'zones' THEN
            affected := EXISTS (SELECT FROM locations WHERE zone_id = OLD.id AND deleted_at IS NULL);
        WHEN 'skus' THEN
            IF (NEW.base_uom, NEW.tracking, NEW.discrete)
                IS DISTINCT FROM (OLD.base_uom, OLD.tracking, OLD.discrete)
                AND EXISTS (SELECT FROM stock_balances WHERE sku_id = OLD.id) THEN
                RAISE EXCEPTION 'Posted SKU cannot change base unit, tracking or precision';
            END IF;
            IF NEW.rotation = 'FEFO' AND EXISTS (
                SELECT FROM stock_balances b LEFT JOIN lots l ON l.id = b.lot_id
                WHERE b.sku_id = OLD.id AND b.on_hand > 0 AND l.expires_on IS NULL
            ) THEN
                RAISE EXCEPTION 'FEFO requires expiry dates on existing stock';
            END IF;
            affected := EXISTS (SELECT FROM stock_balances WHERE sku_id = OLD.id AND on_hand > 0)
                OR EXISTS (SELECT FROM stock_reservations WHERE sku_id = OLD.id AND qty > released + fulfilled)
                OR EXISTS (SELECT FROM purchase_order_lines l JOIN purchase_orders o ON o.id = l.order_id
                           WHERE l.sku_id = OLD.id AND o.status IN ('DRAFT','RELEASED'))
                OR EXISTS (SELECT FROM sales_order_lines l JOIN sales_orders o ON o.id = l.order_id
                           WHERE l.sku_id = OLD.id AND o.status IN ('DRAFT','RELEASED'))
                OR EXISTS (SELECT FROM return_lines l JOIN return_orders o ON o.id = l.order_id
                           WHERE l.sku_id = OLD.id AND o.status IN ('DRAFT','RELEASED'))
                OR EXISTS (SELECT FROM transfer_lines l JOIN transfers o ON o.id = l.transfer_id
                           WHERE l.sku_id = OLD.id AND o.status IN ('DRAFT','RELEASED'))
                OR EXISTS (SELECT FROM receipt_lines l JOIN receipts o ON o.id = l.receipt_id
                           WHERE l.sku_id = OLD.id AND o.status IN ('DRAFT','RELEASED'));
        WHEN 'partners' THEN
            affected := EXISTS (SELECT FROM purchase_orders WHERE partner_id = OLD.id AND status IN ('DRAFT','RELEASED'))
                OR EXISTS (SELECT FROM sales_orders WHERE partner_id = OLD.id AND status IN ('DRAFT','RELEASED'))
                OR EXISTS (SELECT FROM return_orders WHERE partner_id = OLD.id AND status IN ('DRAFT','RELEASED'))
                OR EXISTS (SELECT FROM asns WHERE supplier_id = OLD.id AND status IN ('DRAFT','RELEASED'))
                OR EXISTS (SELECT FROM shipments WHERE carrier_id = OLD.id AND status IN ('DRAFT','RELEASED'))
                OR EXISTS (SELECT FROM sample_loans WHERE borrower_id = OLD.id AND status = 'RELEASED');
        WHEN 'categories' THEN
            affected := EXISTS (SELECT FROM categories WHERE parent_id = OLD.id AND deleted_at IS NULL)
                OR EXISTS (SELECT FROM skus WHERE category_id = OLD.id AND deleted_at IS NULL);
        WHEN 'license_plates' THEN
            affected := EXISTS (SELECT FROM stock_balances WHERE lpn_id = OLD.id AND on_hand > 0)
                OR EXISTS (SELECT FROM license_plates WHERE parent_id = OLD.id AND deleted_at IS NULL);
            IF affected AND NEW.parent_id IS DISTINCT FROM OLD.parent_id THEN
                RAISE EXCEPTION 'An occupied LPN tree cannot be reparented';
            END IF;
    END CASE;
    IF affected AND NEW.deleted_at IS NOT NULL AND OLD.deleted_at IS NULL THEN
        RAISE EXCEPTION 'Master record has stock or open dependencies';
    END IF;
    RETURN NEW;
END
$$
-- next
CREATE FUNCTION wms.guard_document_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    old_data jsonb := to_jsonb(OLD);
    new_data jsonb := to_jsonb(NEW);
    prior text := old_data->>'status';
    target text := new_data->>'status';
    active boolean := false;
BEGIN
    IF prior IN ('CLOSED','CANCELLED') AND new_data IS DISTINCT FROM old_data THEN
        RAISE EXCEPTION 'Terminal workflow document cannot be changed';
    END IF;
    IF prior IN ('RELEASED','APPROVED','PACKED') AND
       (new_data - 'status') IS DISTINCT FROM (old_data - 'status') THEN
        RAISE EXCEPTION 'Released workflow document fields are immutable';
    END IF;
    IF (prior, target) IN (('RELEASED','DRAFT'),('APPROVED','DRAFT'),('PACKED','OPEN')) THEN
        RAISE EXCEPTION 'Workflow cannot return to draft';
    END IF;
    IF target IN ('CANCELLED','CLOSED') AND target IS DISTINCT FROM prior THEN
        CASE TG_TABLE_NAME
            WHEN 'sales_orders' THEN
                active := EXISTS (SELECT FROM sales_order_lines l JOIN stock_reservations r ON r.sales_line_id = l.id
                                  WHERE l.order_id = OLD.id AND r.qty > r.released + r.fulfilled);
            WHEN 'transfers' THEN
                active := EXISTS (SELECT FROM transfer_lines l JOIN stock_reservations r ON r.transfer_line_id = l.id
                                  WHERE l.transfer_id = OLD.id AND r.qty > r.released + r.fulfilled)
                    OR EXISTS (SELECT FROM transfer_lines l JOIN dispatch_lines d ON d.transfer_line_id = l.id
                               JOIN transfer_progress p ON p.dispatch_line_id = d.id
                               WHERE l.transfer_id = OLD.id AND p.in_transit > 0);
            WHEN 'packages' THEN
                active := EXISTS (SELECT FROM package_items i JOIN effective_postings p ON p.package_item_id = i.id
                                  WHERE i.package_id = OLD.id);
            WHEN 'shipments' THEN
                active := EXISTS (SELECT FROM packages b JOIN package_items i ON i.package_id = b.id
                                  JOIN effective_postings p ON p.package_item_id = i.id WHERE b.shipment_id = OLD.id);
            WHEN 'sample_loans' THEN
                active := EXISTS (SELECT FROM stock_balances WHERE loan_id = OLD.id AND on_hand > 0);
            WHEN 'sample_records' THEN
                active := EXISTS (SELECT FROM stock_balances WHERE sample_id = OLD.id AND on_hand > 0);
            ELSE NULL;
        END CASE;
        IF active THEN RAISE EXCEPTION 'Workflow still has committed, dispatched or posted stock'; END IF;
    END IF;
    RETURN NEW;
END
$$
-- next
CREATE FUNCTION wms.guard_detail_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
BEGIN
    IF to_jsonb(OLD) - 'status' IS DISTINCT FROM to_jsonb(NEW) - 'status' THEN
        RAISE EXCEPTION 'Workflow detail is immutable; create a replacement detail';
    END IF;
    RETURN NEW;
END
$$
-- next
CREATE FUNCTION wms.audit_document_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    previous jsonb;
    current_row jsonb;
    identity jsonb;
    actor bigint := nullif(current_setting('wms.actor_id', true), '')::bigint;
    request text := coalesce(nullif(current_setting('wms.request_id', true), ''), txid_current()::text);
BEGIN
    IF TG_OP <> 'INSERT' THEN previous := to_jsonb(OLD); END IF;
    IF TG_OP <> 'DELETE' THEN current_row := to_jsonb(NEW); END IF;
    IF previous IS NOT DISTINCT FROM current_row THEN RETURN NULL; END IF;
    identity := coalesce(current_row, previous);
    INSERT INTO audit_log(actor_id, actor_type, action, entity, entity_id, request_id, changes)
    VALUES (actor, CASE WHEN actor IS NULL THEN 'SYSTEM' ELSE 'USER' END, TG_OP, TG_TABLE_NAME,
            coalesce(identity->>'id', identity->>'code',
                     (SELECT jsonb_object_agg(k,v)::text FROM jsonb_each(identity) j(k,v)
                      WHERE k IN ('sku_id','uom_code','partner_id','role','wave_id','sales_line_id'))),
            request, jsonb_build_object('old', previous, 'new', current_row));
    RETURN NULL;
END
$$
-- next
DO $$
DECLARE
    relation text;
BEGIN
    FOREACH relation IN ARRAY ARRAY[
        'users','warehouses','zones','locations','categories','skus','sku_uoms','barcodes',
        'partners','partner_roles','partner_addresses','lots','serials','license_plates',
        'purchase_orders','purchase_order_lines','sales_orders','sales_order_lines','return_orders',
        'return_lines','transfers','transfer_lines','dispatch_lines','asns','asn_lines','receipts',
        'receipt_lines','qc_decisions','putaway_tasks','waves','wave_lines','shipments','packages',
        'adjustments','cycle_counts','count_observations','sample_records','sample_loans'
    ] LOOP
        EXECUTE format('CREATE TRIGGER serialize_configuration BEFORE INSERT OR UPDATE OR DELETE ON wms.%I
                       FOR EACH STATEMENT EXECUTE FUNCTION wms.serialize_configuration()', relation);
        EXECUTE format('CREATE TRIGGER audit_document AFTER INSERT OR UPDATE OR DELETE ON wms.%I
                       FOR EACH ROW EXECUTE FUNCTION wms.audit_document_change()', relation);
    END LOOP;
    FOREACH relation IN ARRAY ARRAY['warehouses','zones','locations','categories','skus','partners','license_plates'] LOOP
        EXECUTE format('CREATE TRIGGER guard_master BEFORE UPDATE ON wms.%I
                       FOR EACH ROW EXECUTE FUNCTION wms.guard_master_change()', relation);
    END LOOP;
    FOREACH relation IN ARRAY ARRAY[
        'users','warehouses','zones','locations','categories','skus','sku_uoms',
        'barcodes','partners','partner_addresses','license_plates','lots','serials'
    ] LOOP
        EXECUTE format('CREATE TRIGGER preserve_master BEFORE DELETE OR TRUNCATE ON wms.%I
                       FOR EACH STATEMENT EXECUTE FUNCTION wms.reject_history_change()', relation);
    END LOOP;
    FOREACH relation IN ARRAY ARRAY[
        'purchase_orders','sales_orders','return_orders','transfers','asns','receipts','waves','shipments',
        'packages','adjustments','cycle_counts','sample_records','sample_loans','qc_decisions','putaway_tasks'
    ] LOOP
        EXECUTE format('CREATE TRIGGER guard_document BEFORE UPDATE ON wms.%I
                       FOR EACH ROW EXECUTE FUNCTION wms.guard_document_change()', relation);
    END LOOP;
    FOREACH relation IN ARRAY ARRAY[
        'purchase_order_lines','sales_order_lines','return_lines','transfer_lines','dispatch_lines',
        'asn_lines','receipt_lines','qc_decisions','putaway_tasks','count_observations'
    ] LOOP
        EXECUTE format('CREATE TRIGGER guard_detail BEFORE UPDATE ON wms.%I
                       FOR EACH ROW EXECUTE FUNCTION wms.guard_detail_change()', relation);
    END LOOP;
END
$$
-- next
CREATE TRIGGER lpn_hierarchy BEFORE INSERT OR UPDATE OF parent_id ON wms.license_plates
FOR EACH ROW EXECUTE FUNCTION wms.check_hierarchy()
-- next
CREATE VIEW wms.shipment_progress AS
SELECT s.id AS shipment_id, count(i.id) AS packed_items,
       count(p.id) AS shipped_items,
       coalesce(sum(i.qty) FILTER (WHERE p.id IS NOT NULL), 0) AS shipped_qty,
       CASE WHEN count(p.id) = 0 THEN s.status
            WHEN count(i.id) = count(p.id) THEN 'SHIPPED'
            ELSE 'PARTIALLY_SHIPPED' END AS status
FROM wms.shipments s LEFT JOIN wms.packages b ON b.shipment_id = s.id AND b.status = 'PACKED'
LEFT JOIN wms.package_items i ON i.package_id = b.id
LEFT JOIN wms.effective_postings p ON p.package_item_id = i.id GROUP BY s.id
-- next
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'wms_runtime') THEN
        CREATE ROLE wms_runtime NOLOGIN;
    END IF;
END
$$
-- next
REVOKE ALL ON SCHEMA wms FROM PUBLIC
-- next
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA wms FROM PUBLIC
-- next
GRANT USAGE ON SCHEMA wms TO wms_runtime
-- next
GRANT SELECT ON ALL TABLES IN SCHEMA wms TO wms_runtime
-- next
REVOKE SELECT ON wms.posting_requests, wms.audit_log FROM wms_runtime
-- next
GRANT EXECUTE ON FUNCTION wms.post_stock(text,bigint,text,bigint,jsonb),
    wms.reserve_stock(text,bigint,bigint,bigint,numeric,timestamptz),
    wms.allocate_stock(text,bigint,bigint,numeric),
    wms.release_stock(text,bigint,bigint,boolean),
    wms.confirm_pick(text,bigint,bigint,bigint,numeric,bigint),
    wms.pack_stock(text,bigint,bigint,bigint,numeric),
    wms.ship_item(text,bigint,bigint) TO wms_runtime
