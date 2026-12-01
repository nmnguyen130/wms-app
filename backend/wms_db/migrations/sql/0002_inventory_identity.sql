CREATE TABLE wms.lots (
	id BIGSERIAL NOT NULL,
	sku_id BIGINT NOT NULL,
	code TEXT NOT NULL,
	manufactured_on DATE,
	expires_on DATE,
	CONSTRAINT pk_lots PRIMARY KEY (id),
	CONSTRAINT ck_lots_dates CHECK (expires_on >= manufactured_on),
	CONSTRAINT uq_lots_sku_id_id UNIQUE (sku_id, id),
	CONSTRAINT uq_lots_sku_id_code UNIQUE (sku_id, code),
	CONSTRAINT fk_lots_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id)
)
-- next
CREATE TABLE wms.serials (
	id BIGSERIAL NOT NULL,
	sku_id BIGINT NOT NULL,
	lot_id BIGINT,
	code TEXT NOT NULL,
	CONSTRAINT pk_serials PRIMARY KEY (id),
	CONSTRAINT fk_serials_sku_id_lot_id FOREIGN KEY(sku_id, lot_id) REFERENCES wms.lots (sku_id, id),
	CONSTRAINT uq_serials_sku_id_id UNIQUE (sku_id, id),
	CONSTRAINT uq_serials_sku_id_code UNIQUE (sku_id, code),
	CONSTRAINT fk_serials_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id)
)
-- next
CREATE TABLE wms.license_plates (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	parent_id BIGINT,
	kind TEXT NOT NULL,
	deleted_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT pk_license_plates PRIMARY KEY (id),
	CONSTRAINT ck_license_plates_kind CHECK (kind IN ('PALLET','TOTE','CARTON')),
	CONSTRAINT uq_license_plates_code UNIQUE (code),
	CONSTRAINT fk_license_plates_parent_id FOREIGN KEY(parent_id) REFERENCES wms.license_plates (id)
)
-- next
CREATE INDEX ix_license_plates_parent_id ON wms.license_plates (parent_id)
-- next
CREATE TABLE wms.stock_statuses (
	code TEXT NOT NULL,
	CONSTRAINT pk_stock_statuses PRIMARY KEY (code)
)
-- next
CREATE TABLE wms.warehouse_skus (
	warehouse_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	CONSTRAINT pk_warehouse_skus PRIMARY KEY (warehouse_id, sku_id),
	CONSTRAINT fk_warehouse_skus_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id),
	CONSTRAINT fk_warehouse_skus_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id)
)
-- next
CREATE INDEX ix_warehouse_skus_sku_id ON wms.warehouse_skus (sku_id)
