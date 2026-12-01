CREATE FUNCTION wms.check_hierarchy() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
DECLARE
    ancestor bigint := NEW.parent_id;
BEGIN
    PERFORM pg_advisory_xact_lock(81400);
    WHILE ancestor IS NOT NULL LOOP
        IF ancestor = NEW.id THEN
            RAISE EXCEPTION 'Hierarchy cycle in %', TG_TABLE_NAME USING ERRCODE = '23514';
        END IF;
        EXECUTE format('SELECT parent_id FROM wms.%I WHERE id = $1', TG_TABLE_NAME)
            INTO ancestor USING ancestor;
    END LOOP;
    RETURN NEW;
END
$$
-- next
CREATE TRIGGER location_hierarchy BEFORE INSERT OR UPDATE OF parent_id ON wms.locations
FOR EACH ROW EXECUTE FUNCTION wms.check_hierarchy()
-- next
CREATE TRIGGER category_hierarchy BEFORE INSERT OR UPDATE OF parent_id ON wms.categories
FOR EACH ROW EXECUTE FUNCTION wms.check_hierarchy()
-- next
CREATE FUNCTION wms.check_sku_uom() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
BEGIN
    IF NEW.uom_code = (SELECT base_uom FROM skus WHERE id = NEW.sku_id)
       AND (NEW.factor <> 1 OR NEW.deleted_at IS NOT NULL) THEN
        RAISE EXCEPTION 'Base UoM factor must remain one' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$
-- next
CREATE TRIGGER check_sku_uom BEFORE INSERT OR UPDATE ON wms.sku_uoms
FOR EACH ROW EXECUTE FUNCTION wms.check_sku_uom()
-- next
CREATE FUNCTION wms.ensure_base_uom() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.base_uom IS DISTINCT FROM NEW.base_uom THEN
        RAISE EXCEPTION 'Base UoM is immutable; create a replacement SKU';
    ELSIF TG_OP = 'INSERT' THEN
        INSERT INTO sku_uoms(sku_id, uom_code, factor) VALUES (NEW.id, NEW.base_uom, 1);
    END IF;
    RETURN NEW;
END
$$
-- next
CREATE TRIGGER ensure_base_uom AFTER INSERT OR UPDATE OF base_uom ON wms.skus
FOR EACH ROW EXECUTE FUNCTION wms.ensure_base_uom()
-- next
CREATE FUNCTION wms.check_timezone() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, wms, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_timezone_names WHERE name = NEW.timezone) THEN
        RAISE EXCEPTION 'Unknown warehouse timezone %', NEW.timezone USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$
-- next
CREATE TRIGGER check_timezone BEFORE INSERT OR UPDATE OF timezone ON wms.warehouses
FOR EACH ROW EXECUTE FUNCTION wms.check_timezone()
