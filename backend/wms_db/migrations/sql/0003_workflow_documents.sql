CREATE TABLE wms.purchase_orders (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	partner_id BIGINT NOT NULL,
	status TEXT DEFAULT 'DRAFT' NOT NULL,
	CONSTRAINT pk_purchase_orders PRIMARY KEY (id),
	CONSTRAINT ck_purchase_orders_status CHECK (status IN ('DRAFT', 'RELEASED', 'CLOSED', 'CANCELLED')),
	CONSTRAINT uq_purchase_orders_id_warehouse_id UNIQUE (id, warehouse_id),
	CONSTRAINT uq_purchase_orders_code UNIQUE (code),
	CONSTRAINT fk_purchase_orders_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id),
	CONSTRAINT fk_purchase_orders_partner_id FOREIGN KEY(partner_id) REFERENCES wms.partners (id)
)
-- next
CREATE INDEX ix_purchase_orders_partner_id ON wms.purchase_orders (partner_id)
-- next
CREATE INDEX ix_purchase_orders_warehouse_id ON wms.purchase_orders (warehouse_id)
-- next
CREATE TABLE wms.purchase_order_lines (
	id BIGSERIAL NOT NULL,
	order_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	qty NUMERIC NOT NULL,
	CONSTRAINT pk_purchase_order_lines PRIMARY KEY (id),
	CONSTRAINT ck_purchase_order_lines_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT fk_purchase_order_lines_order_id_warehouse_id FOREIGN KEY(order_id, warehouse_id) REFERENCES wms.purchase_orders (id, warehouse_id),
	CONSTRAINT uq_purchase_order_lines_id_warehouse_id_sku_id UNIQUE (id, warehouse_id, sku_id),
	CONSTRAINT uq_purchase_order_lines_id_sku_id UNIQUE (id, sku_id),
	CONSTRAINT uq_purchase_order_lines_id_order_id_warehouse_id_sku_id UNIQUE (id, order_id, warehouse_id, sku_id),
	CONSTRAINT fk_purchase_order_lines_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id)
)
-- next
CREATE INDEX ix_purchase_order_lines_order_id ON wms.purchase_order_lines (order_id)
-- next
CREATE INDEX ix_purchase_order_lines_sku_id ON wms.purchase_order_lines (sku_id)
-- next
CREATE TABLE wms.sales_orders (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	partner_id BIGINT NOT NULL,
	status TEXT DEFAULT 'DRAFT' NOT NULL,
	CONSTRAINT pk_sales_orders PRIMARY KEY (id),
	CONSTRAINT ck_sales_orders_status CHECK (status IN ('DRAFT', 'RELEASED', 'CLOSED', 'CANCELLED')),
	CONSTRAINT uq_sales_orders_id_warehouse_id UNIQUE (id, warehouse_id),
	CONSTRAINT uq_sales_orders_code UNIQUE (code),
	CONSTRAINT fk_sales_orders_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id),
	CONSTRAINT fk_sales_orders_partner_id FOREIGN KEY(partner_id) REFERENCES wms.partners (id)
)
-- next
CREATE INDEX ix_sales_orders_partner_id ON wms.sales_orders (partner_id)
-- next
CREATE INDEX ix_sales_orders_warehouse_id ON wms.sales_orders (warehouse_id)
-- next
CREATE TABLE wms.sales_order_lines (
	id BIGSERIAL NOT NULL,
	order_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	qty NUMERIC NOT NULL,
	CONSTRAINT pk_sales_order_lines PRIMARY KEY (id),
	CONSTRAINT ck_sales_order_lines_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT fk_sales_order_lines_order_id_warehouse_id FOREIGN KEY(order_id, warehouse_id) REFERENCES wms.sales_orders (id, warehouse_id),
	CONSTRAINT uq_sales_order_lines_id_warehouse_id_sku_id UNIQUE (id, warehouse_id, sku_id),
	CONSTRAINT uq_sales_order_lines_id_sku_id UNIQUE (id, sku_id),
	CONSTRAINT uq_sales_order_lines_id_order_id_warehouse_id_sku_id UNIQUE (id, order_id, warehouse_id, sku_id),
	CONSTRAINT fk_sales_order_lines_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id)
)
-- next
CREATE INDEX ix_sales_order_lines_order_id ON wms.sales_order_lines (order_id)
-- next
CREATE INDEX ix_sales_order_lines_sku_id ON wms.sales_order_lines (sku_id)
-- next
CREATE TABLE wms.return_orders (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	partner_id BIGINT NOT NULL,
	status TEXT DEFAULT 'DRAFT' NOT NULL,
	CONSTRAINT pk_return_orders PRIMARY KEY (id),
	CONSTRAINT ck_return_orders_status CHECK (status IN ('DRAFT', 'RELEASED', 'CLOSED', 'CANCELLED')),
	CONSTRAINT uq_return_orders_id_warehouse_id UNIQUE (id, warehouse_id),
	CONSTRAINT uq_return_orders_code UNIQUE (code),
	CONSTRAINT fk_return_orders_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id),
	CONSTRAINT fk_return_orders_partner_id FOREIGN KEY(partner_id) REFERENCES wms.partners (id)
)
-- next
CREATE INDEX ix_return_orders_partner_id ON wms.return_orders (partner_id)
-- next
CREATE INDEX ix_return_orders_warehouse_id ON wms.return_orders (warehouse_id)
-- next
CREATE TABLE wms.return_lines (
	id BIGSERIAL NOT NULL,
	order_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	qty NUMERIC NOT NULL,
	sales_line_id BIGINT,
	CONSTRAINT pk_return_lines PRIMARY KEY (id),
	CONSTRAINT fk_return_lines_sales_line_id_sku_id FOREIGN KEY(sales_line_id, sku_id) REFERENCES wms.sales_order_lines (id, sku_id),
	CONSTRAINT ck_return_lines_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT fk_return_lines_order_id_warehouse_id FOREIGN KEY(order_id, warehouse_id) REFERENCES wms.return_orders (id, warehouse_id),
	CONSTRAINT uq_return_lines_id_warehouse_id_sku_id UNIQUE (id, warehouse_id, sku_id),
	CONSTRAINT uq_return_lines_id_sku_id UNIQUE (id, sku_id),
	CONSTRAINT uq_return_lines_id_order_id_warehouse_id_sku_id UNIQUE (id, order_id, warehouse_id, sku_id),
	CONSTRAINT fk_return_lines_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id)
)
-- next
CREATE INDEX ix_return_lines_order_id ON wms.return_lines (order_id)
-- next
CREATE INDEX ix_return_lines_sales_line_id ON wms.return_lines (sales_line_id)
-- next
CREATE INDEX ix_return_lines_sku_id ON wms.return_lines (sku_id)
-- next
CREATE TABLE wms.transfers (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	destination_id BIGINT NOT NULL,
	status TEXT DEFAULT 'DRAFT' NOT NULL,
	CONSTRAINT pk_transfers PRIMARY KEY (id),
	CONSTRAINT ck_transfers_status CHECK (status IN ('DRAFT', 'RELEASED', 'CLOSED', 'CANCELLED')),
	CONSTRAINT ck_transfers_distinct_warehouses CHECK (warehouse_id <> destination_id),
	CONSTRAINT uq_transfers_id_warehouse_id_destination_id UNIQUE (id, warehouse_id, destination_id),
	CONSTRAINT uq_transfers_code UNIQUE (code),
	CONSTRAINT fk_transfers_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id),
	CONSTRAINT fk_transfers_destination_id FOREIGN KEY(destination_id) REFERENCES wms.warehouses (id)
)
-- next
CREATE INDEX ix_transfers_destination_id ON wms.transfers (destination_id)
-- next
CREATE INDEX ix_transfers_warehouse_id ON wms.transfers (warehouse_id)
-- next
CREATE TABLE wms.transfer_lines (
	id BIGSERIAL NOT NULL,
	transfer_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	destination_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	qty NUMERIC NOT NULL,
	CONSTRAINT pk_transfer_lines PRIMARY KEY (id),
	CONSTRAINT ck_transfer_lines_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT fk_transfer_lines_transfer_id_warehouse_id_destination_id FOREIGN KEY(transfer_id, warehouse_id, destination_id) REFERENCES wms.transfers (id, warehouse_id, destination_id),
	CONSTRAINT uq_transfer_lines_id_warehouse_id_destination_id_sku_id UNIQUE (id, warehouse_id, destination_id, sku_id),
	CONSTRAINT uq_transfer_lines_id_warehouse_id_sku_id UNIQUE (id, warehouse_id, sku_id),
	CONSTRAINT fk_transfer_lines_transfer_id FOREIGN KEY(transfer_id) REFERENCES wms.transfers (id),
	CONSTRAINT fk_transfer_lines_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id)
)
-- next
CREATE INDEX ix_transfer_lines_sku_id ON wms.transfer_lines (sku_id)
-- next
CREATE INDEX ix_transfer_lines_transfer_id ON wms.transfer_lines (transfer_id)
-- next
CREATE TABLE wms.dispatch_lines (
	id BIGSERIAL NOT NULL,
	transfer_line_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	destination_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	transit_location_id BIGINT NOT NULL,
	qty NUMERIC NOT NULL,
	CONSTRAINT pk_dispatch_lines PRIMARY KEY (id),
	CONSTRAINT fk_dispatch_lines_warehouse_id_transit_location_id FOREIGN KEY(warehouse_id, transit_location_id) REFERENCES wms.locations (warehouse_id, id),
	CONSTRAINT ck_dispatch_lines_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT fk_dispatch_lines_transfer_line_id_warehouse_id_destina_25ff FOREIGN KEY(transfer_line_id, warehouse_id, destination_id, sku_id) REFERENCES wms.transfer_lines (id, warehouse_id, destination_id, sku_id),
	CONSTRAINT uq_dispatch_lines_id_destination_id_sku_id UNIQUE (id, destination_id, sku_id),
	CONSTRAINT uq_dispatch_lines_id_warehouse_id_transit_location_id_sku_id UNIQUE (id, warehouse_id, transit_location_id, sku_id),
	CONSTRAINT fk_dispatch_lines_transfer_line_id FOREIGN KEY(transfer_line_id) REFERENCES wms.transfer_lines (id)
)
-- next
CREATE INDEX ix_dispatch_lines_transfer_line_id ON wms.dispatch_lines (transfer_line_id)
-- next
CREATE INDEX ix_dispatch_lines_transit_location_id ON wms.dispatch_lines (transit_location_id)
-- next
CREATE INDEX ix_dispatch_lines_warehouse_id ON wms.dispatch_lines (warehouse_id)
-- next
CREATE TABLE wms.asns (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	supplier_id BIGINT NOT NULL,
	status TEXT DEFAULT 'DRAFT' NOT NULL,
	CONSTRAINT pk_asns PRIMARY KEY (id),
	CONSTRAINT ck_asns_status CHECK (status IN ('DRAFT', 'RELEASED', 'CLOSED', 'CANCELLED')),
	CONSTRAINT uq_asns_id_warehouse_id UNIQUE (id, warehouse_id),
	CONSTRAINT uq_asns_code UNIQUE (code),
	CONSTRAINT fk_asns_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id),
	CONSTRAINT fk_asns_supplier_id FOREIGN KEY(supplier_id) REFERENCES wms.partners (id)
)
-- next
CREATE INDEX ix_asns_supplier_id ON wms.asns (supplier_id)
-- next
CREATE INDEX ix_asns_warehouse_id ON wms.asns (warehouse_id)
-- next
CREATE TABLE wms.asn_lines (
	id BIGSERIAL NOT NULL,
	order_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	qty NUMERIC NOT NULL,
	purchase_line_id BIGINT,
	CONSTRAINT pk_asn_lines PRIMARY KEY (id),
	CONSTRAINT fk_asn_lines_purchase_line_id_warehouse_id_sku_id FOREIGN KEY(purchase_line_id, warehouse_id, sku_id) REFERENCES wms.purchase_order_lines (id, warehouse_id, sku_id),
	CONSTRAINT ck_asn_lines_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT fk_asn_lines_order_id_warehouse_id FOREIGN KEY(order_id, warehouse_id) REFERENCES wms.asns (id, warehouse_id),
	CONSTRAINT uq_asn_lines_id_warehouse_id_sku_id UNIQUE (id, warehouse_id, sku_id),
	CONSTRAINT uq_asn_lines_id_sku_id UNIQUE (id, sku_id),
	CONSTRAINT uq_asn_lines_id_order_id_warehouse_id_sku_id UNIQUE (id, order_id, warehouse_id, sku_id),
	CONSTRAINT fk_asn_lines_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id)
)
-- next
CREATE INDEX ix_asn_lines_order_id ON wms.asn_lines (order_id)
-- next
CREATE INDEX ix_asn_lines_purchase_line_id ON wms.asn_lines (purchase_line_id)
-- next
CREATE INDEX ix_asn_lines_sku_id ON wms.asn_lines (sku_id)
-- next
CREATE TABLE wms.receipts (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	receiving_location_id BIGINT NOT NULL,
	status TEXT DEFAULT 'DRAFT' NOT NULL,
	CONSTRAINT pk_receipts PRIMARY KEY (id),
	CONSTRAINT fk_receipts_warehouse_id_receiving_location_id FOREIGN KEY(warehouse_id, receiving_location_id) REFERENCES wms.locations (warehouse_id, id),
	CONSTRAINT ck_receipts_status CHECK (status IN ('DRAFT', 'RELEASED', 'CLOSED', 'CANCELLED')),
	CONSTRAINT uq_receipts_id_warehouse_id UNIQUE (id, warehouse_id),
	CONSTRAINT uq_receipts_code UNIQUE (code),
	CONSTRAINT fk_receipts_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id)
)
-- next
CREATE INDEX ix_receipts_receiving_location_id ON wms.receipts (receiving_location_id)
-- next
CREATE INDEX ix_receipts_warehouse_id ON wms.receipts (warehouse_id)
-- next
CREATE TABLE wms.receipt_lines (
	id BIGSERIAL NOT NULL,
	receipt_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	source_kind TEXT NOT NULL,
	purchase_line_id BIGINT,
	asn_line_id BIGINT,
	return_line_id BIGINT,
	dispatch_line_id BIGINT,
	qty NUMERIC NOT NULL,
	CONSTRAINT pk_receipt_lines PRIMARY KEY (id),
	CONSTRAINT ck_receipt_lines_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT fk_receipt_lines_receipt_id_warehouse_id FOREIGN KEY(receipt_id, warehouse_id) REFERENCES wms.receipts (id, warehouse_id),
	CONSTRAINT fk_receipt_lines_purchase_line_id_warehouse_id_sku_id FOREIGN KEY(purchase_line_id, warehouse_id, sku_id) REFERENCES wms.purchase_order_lines (id, warehouse_id, sku_id),
	CONSTRAINT fk_receipt_lines_asn_line_id_warehouse_id_sku_id FOREIGN KEY(asn_line_id, warehouse_id, sku_id) REFERENCES wms.asn_lines (id, warehouse_id, sku_id),
	CONSTRAINT fk_receipt_lines_return_line_id_warehouse_id_sku_id FOREIGN KEY(return_line_id, warehouse_id, sku_id) REFERENCES wms.return_lines (id, warehouse_id, sku_id),
	CONSTRAINT fk_receipt_lines_dispatch_line_id_warehouse_id_sku_id FOREIGN KEY(dispatch_line_id, warehouse_id, sku_id) REFERENCES wms.dispatch_lines (id, destination_id, sku_id),
	CONSTRAINT ck_receipt_lines_source CHECK (
            source_kind IN ('UNSCHEDULED','PO','ASN','RMA','TRANSFER')
            AND (purchase_line_id IS NOT NULL) = (source_kind = 'PO')
            AND (asn_line_id IS NOT NULL) = (source_kind = 'ASN')
            AND (return_line_id IS NOT NULL) = (source_kind = 'RMA')
            AND (dispatch_line_id IS NOT NULL) = (source_kind = 'TRANSFER')
        ),
	CONSTRAINT uq_receipt_lines_id_warehouse_id_sku_id UNIQUE (id, warehouse_id, sku_id),
	CONSTRAINT fk_receipt_lines_receipt_id FOREIGN KEY(receipt_id) REFERENCES wms.receipts (id),
	CONSTRAINT fk_receipt_lines_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id)
)
-- next
CREATE INDEX ix_receipt_lines_asn_line_id ON wms.receipt_lines (asn_line_id)
-- next
CREATE INDEX ix_receipt_lines_dispatch_line_id ON wms.receipt_lines (dispatch_line_id)
-- next
CREATE INDEX ix_receipt_lines_purchase_line_id ON wms.receipt_lines (purchase_line_id)
-- next
CREATE INDEX ix_receipt_lines_receipt_id ON wms.receipt_lines (receipt_id)
-- next
CREATE INDEX ix_receipt_lines_return_line_id ON wms.receipt_lines (return_line_id)
-- next
CREATE INDEX ix_receipt_lines_sku_id ON wms.receipt_lines (sku_id)
-- next
CREATE TABLE wms.qc_decisions (
	id BIGSERIAL NOT NULL,
	receipt_line_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	qty NUMERIC NOT NULL,
	status TEXT DEFAULT 'APPROVED' NOT NULL,
	disposition TEXT NOT NULL,
	CONSTRAINT pk_qc_decisions PRIMARY KEY (id),
	CONSTRAINT ck_qc_decisions_status CHECK (status IN ('APPROVED', 'CANCELLED')),
	CONSTRAINT ck_qc_decisions_disposition CHECK (disposition IN ('ACCEPT','REJECT')),
	CONSTRAINT ck_qc_decisions_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT fk_qc_decisions_receipt_line_id_warehouse_id_sku_id FOREIGN KEY(receipt_line_id, warehouse_id, sku_id) REFERENCES wms.receipt_lines (id, warehouse_id, sku_id),
	CONSTRAINT fk_qc_decisions_receipt_line_id FOREIGN KEY(receipt_line_id) REFERENCES wms.receipt_lines (id)
)
-- next
CREATE INDEX ix_qc_decisions_receipt_line_id ON wms.qc_decisions (receipt_line_id)
-- next
CREATE TABLE wms.putaway_tasks (
	id BIGSERIAL NOT NULL,
	receipt_line_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	qty NUMERIC NOT NULL,
	destination_location_id BIGINT NOT NULL,
	status TEXT DEFAULT 'RELEASED' NOT NULL,
	CONSTRAINT pk_putaway_tasks PRIMARY KEY (id),
	CONSTRAINT fk_putaway_tasks_warehouse_id_destination_location_id FOREIGN KEY(warehouse_id, destination_location_id) REFERENCES wms.locations (warehouse_id, id),
	CONSTRAINT ck_putaway_tasks_status CHECK (status IN ('RELEASED', 'CANCELLED')),
	CONSTRAINT ck_putaway_tasks_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT fk_putaway_tasks_receipt_line_id_warehouse_id_sku_id FOREIGN KEY(receipt_line_id, warehouse_id, sku_id) REFERENCES wms.receipt_lines (id, warehouse_id, sku_id),
	CONSTRAINT fk_putaway_tasks_receipt_line_id FOREIGN KEY(receipt_line_id) REFERENCES wms.receipt_lines (id)
)
-- next
CREATE INDEX ix_putaway_tasks_destination_location_id ON wms.putaway_tasks (destination_location_id)
-- next
CREATE INDEX ix_putaway_tasks_receipt_line_id ON wms.putaway_tasks (receipt_line_id)
-- next
CREATE INDEX ix_putaway_tasks_warehouse_id ON wms.putaway_tasks (warehouse_id)
-- next
CREATE TABLE wms.waves (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	status TEXT DEFAULT 'DRAFT' NOT NULL,
	CONSTRAINT pk_waves PRIMARY KEY (id),
	CONSTRAINT ck_waves_status CHECK (status IN ('DRAFT', 'RELEASED', 'CLOSED', 'CANCELLED')),
	CONSTRAINT uq_waves_id_warehouse_id UNIQUE (id, warehouse_id),
	CONSTRAINT uq_waves_code UNIQUE (code),
	CONSTRAINT fk_waves_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id)
)
-- next
CREATE INDEX ix_waves_warehouse_id ON wms.waves (warehouse_id)
-- next
CREATE TABLE wms.wave_lines (
	wave_id BIGINT NOT NULL,
	sales_line_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	CONSTRAINT pk_wave_lines PRIMARY KEY (wave_id, sales_line_id),
	CONSTRAINT fk_wave_lines_wave_id_warehouse_id FOREIGN KEY(wave_id, warehouse_id) REFERENCES wms.waves (id, warehouse_id),
	CONSTRAINT fk_wave_lines_sales_line_id_warehouse_id_sku_id FOREIGN KEY(sales_line_id, warehouse_id, sku_id) REFERENCES wms.sales_order_lines (id, warehouse_id, sku_id)
)
-- next
CREATE INDEX ix_wave_lines_sales_line_id ON wms.wave_lines (sales_line_id)
-- next
CREATE TABLE wms.shipments (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	carrier_id BIGINT,
	staging_location_id BIGINT NOT NULL,
	status TEXT DEFAULT 'DRAFT' NOT NULL,
	CONSTRAINT pk_shipments PRIMARY KEY (id),
	CONSTRAINT fk_shipments_warehouse_id_staging_location_id FOREIGN KEY(warehouse_id, staging_location_id) REFERENCES wms.locations (warehouse_id, id),
	CONSTRAINT ck_shipments_status CHECK (status IN ('DRAFT', 'RELEASED', 'CANCELLED')),
	CONSTRAINT uq_shipments_id_warehouse_id UNIQUE (id, warehouse_id),
	CONSTRAINT uq_shipments_code UNIQUE (code),
	CONSTRAINT fk_shipments_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id),
	CONSTRAINT fk_shipments_carrier_id FOREIGN KEY(carrier_id) REFERENCES wms.partners (id)
)
-- next
CREATE INDEX ix_shipments_carrier_id ON wms.shipments (carrier_id)
-- next
CREATE INDEX ix_shipments_staging_location_id ON wms.shipments (staging_location_id)
-- next
CREATE INDEX ix_shipments_warehouse_id ON wms.shipments (warehouse_id)
-- next
CREATE TABLE wms.packages (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	sales_order_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	shipment_id BIGINT,
	status TEXT DEFAULT 'OPEN' NOT NULL,
	CONSTRAINT pk_packages PRIMARY KEY (id),
	CONSTRAINT ck_packages_status CHECK (status IN ('OPEN', 'PACKED', 'CANCELLED')),
	CONSTRAINT fk_packages_sales_order_id_warehouse_id FOREIGN KEY(sales_order_id, warehouse_id) REFERENCES wms.sales_orders (id, warehouse_id),
	CONSTRAINT fk_packages_shipment_id_warehouse_id FOREIGN KEY(shipment_id, warehouse_id) REFERENCES wms.shipments (id, warehouse_id),
	CONSTRAINT uq_packages_id_sales_order_id_warehouse_id UNIQUE (id, sales_order_id, warehouse_id),
	CONSTRAINT uq_packages_code UNIQUE (code),
	CONSTRAINT fk_packages_sales_order_id FOREIGN KEY(sales_order_id) REFERENCES wms.sales_orders (id),
	CONSTRAINT fk_packages_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id),
	CONSTRAINT fk_packages_shipment_id FOREIGN KEY(shipment_id) REFERENCES wms.shipments (id)
)
-- next
CREATE INDEX ix_packages_sales_order_id ON wms.packages (sales_order_id)
-- next
CREATE INDEX ix_packages_shipment_id ON wms.packages (shipment_id)
-- next
CREATE INDEX ix_packages_warehouse_id ON wms.packages (warehouse_id)
-- next
CREATE TABLE wms.adjustment_reasons (
	code TEXT NOT NULL,
	CONSTRAINT pk_adjustment_reasons PRIMARY KEY (code)
)
-- next
CREATE TABLE wms.adjustments (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	location_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	reason TEXT NOT NULL,
	delta NUMERIC NOT NULL,
	status TEXT DEFAULT 'DRAFT' NOT NULL,
	CONSTRAINT pk_adjustments PRIMARY KEY (id),
	CONSTRAINT fk_adjustments_warehouse_id_location_id FOREIGN KEY(warehouse_id, location_id) REFERENCES wms.locations (warehouse_id, id),
	CONSTRAINT ck_adjustments_delta CHECK (delta <> 0 AND abs(delta) < 1e18 AND delta = round(delta, 6)),
	CONSTRAINT ck_adjustments_status CHECK (status IN ('DRAFT', 'APPROVED', 'CANCELLED')),
	CONSTRAINT uq_adjustments_code UNIQUE (code),
	CONSTRAINT fk_adjustments_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id),
	CONSTRAINT fk_adjustments_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id),
	CONSTRAINT fk_adjustments_reason FOREIGN KEY(reason) REFERENCES wms.adjustment_reasons (code)
)
-- next
CREATE INDEX ix_adjustments_location_id ON wms.adjustments (location_id)
-- next
CREATE INDEX ix_adjustments_reason ON wms.adjustments (reason)
-- next
CREATE INDEX ix_adjustments_sku_id ON wms.adjustments (sku_id)
-- next
CREATE INDEX ix_adjustments_warehouse_id ON wms.adjustments (warehouse_id)
-- next
CREATE TABLE wms.cycle_counts (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	location_id BIGINT NOT NULL,
	status TEXT DEFAULT 'DRAFT' NOT NULL,
	CONSTRAINT pk_cycle_counts PRIMARY KEY (id),
	CONSTRAINT fk_cycle_counts_warehouse_id_location_id FOREIGN KEY(warehouse_id, location_id) REFERENCES wms.locations (warehouse_id, id),
	CONSTRAINT ck_cycle_counts_status CHECK (status IN ('DRAFT', 'APPROVED', 'CANCELLED')),
	CONSTRAINT uq_cycle_counts_code UNIQUE (code),
	CONSTRAINT fk_cycle_counts_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id)
)
-- next
CREATE INDEX ix_cycle_counts_location_id ON wms.cycle_counts (location_id)
-- next
CREATE INDEX ix_cycle_counts_warehouse_id ON wms.cycle_counts (warehouse_id)
-- next
CREATE TABLE wms.count_observations (
	id BIGSERIAL NOT NULL,
	count_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	lot_id BIGINT,
	serial_id BIGINT,
	lpn_id BIGINT,
	stock_status TEXT NOT NULL,
	expected_qty NUMERIC NOT NULL,
	observed_qty NUMERIC NOT NULL,
	CONSTRAINT pk_count_observations PRIMARY KEY (id),
	CONSTRAINT ck_count_observations_count CHECK (expected_qty >= 0 AND expected_qty < 1e18 AND expected_qty = round(expected_qty, 6) AND observed_qty >= 0 AND observed_qty < 1e18 AND observed_qty = round(observed_qty, 6)),
	CONSTRAINT fk_count_observations_sku_id_lot_id FOREIGN KEY(sku_id, lot_id) REFERENCES wms.lots (sku_id, id),
	CONSTRAINT fk_count_observations_sku_id_serial_id FOREIGN KEY(sku_id, serial_id) REFERENCES wms.serials (sku_id, id),
	CONSTRAINT fk_count_observations_count_id FOREIGN KEY(count_id) REFERENCES wms.cycle_counts (id),
	CONSTRAINT fk_count_observations_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id),
	CONSTRAINT fk_count_observations_lpn_id FOREIGN KEY(lpn_id) REFERENCES wms.license_plates (id),
	CONSTRAINT fk_count_observations_stock_status FOREIGN KEY(stock_status) REFERENCES wms.stock_statuses (code)
)
-- next
CREATE INDEX ix_count_observations_count_id ON wms.count_observations (count_id)
-- next
CREATE INDEX ix_count_observations_lpn_id ON wms.count_observations (lpn_id)
-- next
CREATE INDEX ix_count_observations_sku_id ON wms.count_observations (sku_id)
-- next
CREATE INDEX ix_count_observations_stock_status ON wms.count_observations (stock_status)
-- next
CREATE TABLE wms.sample_records (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	vault_location_id BIGINT NOT NULL,
	receipt_line_id BIGINT NOT NULL,
	qty NUMERIC NOT NULL,
	status TEXT DEFAULT 'RELEASED' NOT NULL,
	CONSTRAINT pk_sample_records PRIMARY KEY (id),
	CONSTRAINT fk_sample_records_warehouse_id_vault_location_id FOREIGN KEY(warehouse_id, vault_location_id) REFERENCES wms.locations (warehouse_id, id),
	CONSTRAINT ck_sample_records_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT ck_sample_records_status CHECK (status IN ('RELEASED', 'CANCELLED')),
	CONSTRAINT fk_sample_records_receipt_line_id_warehouse_id_sku_id FOREIGN KEY(receipt_line_id, warehouse_id, sku_id) REFERENCES wms.receipt_lines (id, warehouse_id, sku_id),
	CONSTRAINT uq_sample_records_id_warehouse_id_sku_id UNIQUE (id, warehouse_id, sku_id),
	CONSTRAINT uq_sample_records_code UNIQUE (code),
	CONSTRAINT fk_sample_records_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id),
	CONSTRAINT fk_sample_records_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id)
)
-- next
CREATE INDEX ix_sample_records_receipt_line_id ON wms.sample_records (receipt_line_id)
-- next
CREATE INDEX ix_sample_records_sku_id ON wms.sample_records (sku_id)
-- next
CREATE INDEX ix_sample_records_vault_location_id ON wms.sample_records (vault_location_id)
-- next
CREATE INDEX ix_sample_records_warehouse_id ON wms.sample_records (warehouse_id)
-- next
CREATE TABLE wms.sample_loans (
	id BIGSERIAL NOT NULL,
	code TEXT NOT NULL,
	sample_id BIGINT NOT NULL,
	borrower_id BIGINT NOT NULL,
	qty NUMERIC NOT NULL,
	status TEXT DEFAULT 'RELEASED' NOT NULL,
	CONSTRAINT pk_sample_loans PRIMARY KEY (id),
	CONSTRAINT ck_sample_loans_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT ck_sample_loans_status CHECK (status IN ('RELEASED', 'CANCELLED')),
	CONSTRAINT uq_sample_loans_id_sample_id UNIQUE (id, sample_id),
	CONSTRAINT uq_sample_loans_code UNIQUE (code),
	CONSTRAINT fk_sample_loans_sample_id FOREIGN KEY(sample_id) REFERENCES wms.sample_records (id),
	CONSTRAINT fk_sample_loans_borrower_id FOREIGN KEY(borrower_id) REFERENCES wms.partners (id)
)
-- next
CREATE INDEX ix_sample_loans_borrower_id ON wms.sample_loans (borrower_id)
-- next
CREATE INDEX ix_sample_loans_sample_id ON wms.sample_loans (sample_id)
