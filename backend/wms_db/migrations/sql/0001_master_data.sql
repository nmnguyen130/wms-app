CREATE TABLE wms.users (
	id BIGSERIAL NOT NULL,
	email TEXT NOT NULL,
	deleted_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_users PRIMARY KEY (id),
	CONSTRAINT uq_users_email UNIQUE (email)
)
-- next
CREATE TABLE wms.warehouses (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	name TEXT NOT NULL,
	timezone TEXT DEFAULT 'UTC' NOT NULL,
	deleted_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_warehouses PRIMARY KEY (id),
	CONSTRAINT uq_warehouses_code UNIQUE (code)
)
-- next
CREATE TABLE wms.user_warehouses (
	user_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	assigned_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_user_warehouses PRIMARY KEY (user_id, warehouse_id),
	CONSTRAINT fk_user_warehouses_user_id FOREIGN KEY(user_id) REFERENCES wms.users (id),
	CONSTRAINT fk_user_warehouses_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id)
)
-- next
CREATE INDEX ix_user_warehouses_warehouse_id ON wms.user_warehouses (warehouse_id)
-- next
CREATE TABLE wms.zones (
	id BIGSERIAL NOT NULL,
	warehouse_id BIGINT NOT NULL,
	code TEXT NOT NULL,
	kind TEXT NOT NULL,
	deleted_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_zones PRIMARY KEY (id),
	CONSTRAINT uq_zones_warehouse_id_id UNIQUE (warehouse_id, id),
	CONSTRAINT uq_zones_warehouse_id_code UNIQUE (warehouse_id, code),
	CONSTRAINT fk_zones_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id)
)
-- next
CREATE TABLE wms.locations (
	id BIGSERIAL NOT NULL,
	warehouse_id BIGINT NOT NULL,
	zone_id BIGINT NOT NULL,
	parent_id BIGINT,
	code TEXT NOT NULL,
	barcode TEXT,
	kind TEXT NOT NULL,
	status TEXT DEFAULT 'ACTIVE' NOT NULL,
	can_store BOOLEAN DEFAULT 'true' NOT NULL,
	mixed_skus BOOLEAN DEFAULT 'true' NOT NULL,
	mixed_lots BOOLEAN DEFAULT 'true' NOT NULL,
	deleted_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_locations PRIMARY KEY (id),
	CONSTRAINT ck_locations_kind CHECK (kind IN ('STRUCTURE','STORAGE','RECEIVING','STAGING','TRANSIT','SAMPLE','LOAN')),
	CONSTRAINT ck_locations_status CHECK (status IN ('ACTIVE','BLOCKED','HOLD')),
	CONSTRAINT ck_locations_structure CHECK (kind <> 'STRUCTURE' OR NOT can_store),
	CONSTRAINT fk_locations_warehouse_id_zone_id FOREIGN KEY(warehouse_id, zone_id) REFERENCES wms.zones (warehouse_id, id),
	CONSTRAINT fk_locations_warehouse_id_zone_id_parent_id FOREIGN KEY(warehouse_id, zone_id, parent_id) REFERENCES wms.locations (warehouse_id, zone_id, id),
	CONSTRAINT uq_locations_warehouse_id_zone_id_id UNIQUE (warehouse_id, zone_id, id),
	CONSTRAINT uq_locations_warehouse_id_id UNIQUE (warehouse_id, id),
	CONSTRAINT uq_locations_warehouse_id_code UNIQUE (warehouse_id, code),
	CONSTRAINT uq_locations_barcode UNIQUE (barcode)
)
-- next
CREATE INDEX ix_locations_parent_id ON wms.locations (parent_id)
-- next
CREATE TABLE wms.categories (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	parent_id BIGINT,
	deleted_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_categories PRIMARY KEY (id),
	CONSTRAINT uq_categories_code UNIQUE (code),
	CONSTRAINT fk_categories_parent_id FOREIGN KEY(parent_id) REFERENCES wms.categories (id)
)
-- next
CREATE INDEX ix_categories_parent_id ON wms.categories (parent_id)
-- next
CREATE TABLE wms.uoms (
	code TEXT NOT NULL,
	CONSTRAINT pk_uoms PRIMARY KEY (code)
)
-- next
CREATE TABLE wms.skus (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	name TEXT NOT NULL,
	category_id BIGINT,
	base_uom TEXT NOT NULL,
	tracking TEXT DEFAULT 'NONE' NOT NULL,
	rotation TEXT DEFAULT 'FIFO' NOT NULL,
	discrete BOOLEAN DEFAULT 'true' NOT NULL,
	requires_qc BOOLEAN DEFAULT 'false' NOT NULL,
	deleted_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_skus PRIMARY KEY (id),
	CONSTRAINT ck_skus_tracking CHECK (tracking IN ('NONE','LOT','SERIAL','LOT_SERIAL')),
	CONSTRAINT ck_skus_rotation CHECK (rotation IN ('FIFO','FEFO') AND (rotation <> 'FEFO' OR tracking IN ('LOT','LOT_SERIAL'))),
	CONSTRAINT ck_skus_serial_discrete CHECK (tracking NOT IN ('SERIAL','LOT_SERIAL') OR discrete),
	CONSTRAINT uq_skus_code UNIQUE (code),
	CONSTRAINT fk_skus_category_id FOREIGN KEY(category_id) REFERENCES wms.categories (id),
	CONSTRAINT fk_skus_base_uom FOREIGN KEY(base_uom) REFERENCES wms.uoms (code)
)
-- next
CREATE INDEX ix_skus_base_uom ON wms.skus (base_uom)
-- next
CREATE INDEX ix_skus_category_id ON wms.skus (category_id)
-- next
CREATE TABLE wms.sku_uoms (
	sku_id BIGINT NOT NULL,
	uom_code TEXT NOT NULL,
	factor NUMERIC NOT NULL,
	deleted_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_sku_uoms PRIMARY KEY (sku_id, uom_code),
	CONSTRAINT ck_sku_uoms_factor CHECK (factor > 0 AND factor < 'Infinity'::numeric),
	CONSTRAINT fk_sku_uoms_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id),
	CONSTRAINT fk_sku_uoms_uom_code FOREIGN KEY(uom_code) REFERENCES wms.uoms (code)
)
-- next
CREATE INDEX ix_sku_uoms_uom_code ON wms.sku_uoms (uom_code)
-- next
CREATE TABLE wms.barcodes (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	sku_id BIGINT NOT NULL,
	uom_code TEXT NOT NULL,
	deleted_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_barcodes PRIMARY KEY (id),
	CONSTRAINT fk_barcodes_sku_id_uom_code FOREIGN KEY(sku_id, uom_code) REFERENCES wms.sku_uoms (sku_id, uom_code),
	CONSTRAINT uq_barcodes_code UNIQUE (code)
)
-- next
CREATE INDEX ix_barcodes_sku_id ON wms.barcodes (sku_id)
-- next
CREATE TABLE wms.partners (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	name TEXT NOT NULL,
	deleted_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_partners PRIMARY KEY (id),
	CONSTRAINT uq_partners_code UNIQUE (code)
)
-- next
CREATE TABLE wms.partner_roles (
	partner_id BIGINT NOT NULL,
	role TEXT NOT NULL,
	CONSTRAINT pk_partner_roles PRIMARY KEY (partner_id, role),
	CONSTRAINT fk_partner_roles_partner_id FOREIGN KEY(partner_id) REFERENCES wms.partners (id)
)
-- next
CREATE TABLE wms.partner_addresses (
	id BIGSERIAL NOT NULL,
	partner_id BIGINT NOT NULL,
	address JSONB NOT NULL,
	deleted_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_partner_addresses PRIMARY KEY (id),
	CONSTRAINT uq_partner_addresses_partner_id_id UNIQUE (partner_id, id),
	CONSTRAINT fk_partner_addresses_partner_id FOREIGN KEY(partner_id) REFERENCES wms.partners (id)
)
