CREATE TABLE wms.receipt_layers (
	id BIGSERIAL NOT NULL,
	sku_id BIGINT NOT NULL,
	receipt_line_id BIGINT,
	received_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	CONSTRAINT pk_receipt_layers PRIMARY KEY (id),
	CONSTRAINT uq_receipt_layers_id_sku_id UNIQUE (id, sku_id),
	CONSTRAINT fk_receipt_layers_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id),
	CONSTRAINT fk_receipt_layers_receipt_line_id FOREIGN KEY(receipt_line_id) REFERENCES wms.receipt_lines (id)
)
-- next
CREATE INDEX ix_receipt_layers_receipt_line_id ON wms.receipt_layers (receipt_line_id)
-- next
CREATE INDEX ix_receipt_layers_sku_id ON wms.receipt_layers (sku_id)
-- next
CREATE TABLE wms.stock_balances (
	id BIGSERIAL NOT NULL,
	warehouse_id BIGINT NOT NULL,
	location_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	lot_id BIGINT,
	serial_id BIGINT,
	lpn_id BIGINT,
	stock_status TEXT NOT NULL,
	layer_id BIGINT NOT NULL,
	dispatch_line_id BIGINT,
	receipt_line_id BIGINT,
	sample_id BIGINT,
	loan_id BIGINT,
	on_hand NUMERIC(24, 6) DEFAULT '0' NOT NULL,
	committed NUMERIC(24, 6) DEFAULT '0' NOT NULL,
	CONSTRAINT pk_stock_balances PRIMARY KEY (id),
	CONSTRAINT fk_stock_balances_warehouse_id_location_id FOREIGN KEY(warehouse_id, location_id) REFERENCES wms.locations (warehouse_id, id),
	CONSTRAINT fk_stock_balances_sku_id_lot_id FOREIGN KEY(sku_id, lot_id) REFERENCES wms.lots (sku_id, id),
	CONSTRAINT fk_stock_balances_sku_id_serial_id FOREIGN KEY(sku_id, serial_id) REFERENCES wms.serials (sku_id, id),
	CONSTRAINT fk_stock_balances_layer_id_sku_id FOREIGN KEY(layer_id, sku_id) REFERENCES wms.receipt_layers (id, sku_id),
	CONSTRAINT fk_stock_balances_receipt_line_id_warehouse_id_sku_id FOREIGN KEY(receipt_line_id, warehouse_id, sku_id) REFERENCES wms.receipt_lines (id, warehouse_id, sku_id),
	CONSTRAINT fk_stock_balances_sample_id_warehouse_id_sku_id FOREIGN KEY(sample_id, warehouse_id, sku_id) REFERENCES wms.sample_records (id, warehouse_id, sku_id),
	CONSTRAINT fk_stock_balances_loan_id_sample_id FOREIGN KEY(loan_id, sample_id) REFERENCES wms.sample_loans (id, sample_id),
	CONSTRAINT ck_stock_balances_loan_sample CHECK (loan_id IS NULL OR sample_id IS NOT NULL),
	CONSTRAINT fk_stock_balances_dispatch_line_id_warehouse_id_locatio_f175 FOREIGN KEY(dispatch_line_id, warehouse_id, location_id, sku_id) REFERENCES wms.dispatch_lines (id, warehouse_id, transit_location_id, sku_id),
	CONSTRAINT uq_stock_position UNIQUE NULLS NOT DISTINCT (warehouse_id, location_id, sku_id, lot_id, serial_id, lpn_id, stock_status, layer_id, dispatch_line_id, sample_id, loan_id, receipt_line_id),
	CONSTRAINT uq_stock_balances_id_warehouse_id_sku_id UNIQUE (id, warehouse_id, sku_id),
	CONSTRAINT ck_stock_balances_stock CHECK (committed >= 0 AND committed <= on_hand AND on_hand < 'Infinity'::numeric),
	CONSTRAINT ck_stock_balances_serial_quantity CHECK (serial_id IS NULL OR on_hand IN (0, 1)),
	CONSTRAINT fk_stock_balances_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id),
	CONSTRAINT fk_stock_balances_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id),
	CONSTRAINT fk_stock_balances_lpn_id FOREIGN KEY(lpn_id) REFERENCES wms.license_plates (id),
	CONSTRAINT fk_stock_balances_stock_status FOREIGN KEY(stock_status) REFERENCES wms.stock_statuses (code),
	CONSTRAINT fk_stock_balances_layer_id FOREIGN KEY(layer_id) REFERENCES wms.receipt_layers (id),
	CONSTRAINT fk_stock_balances_dispatch_line_id FOREIGN KEY(dispatch_line_id) REFERENCES wms.dispatch_lines (id)
)
-- next
CREATE INDEX ix_stock_balances_dispatch_line_id ON wms.stock_balances (dispatch_line_id)
-- next
CREATE INDEX ix_stock_balances_layer_id ON wms.stock_balances (layer_id)
-- next
CREATE INDEX ix_stock_balances_loan_id ON wms.stock_balances (loan_id)
-- next
CREATE INDEX ix_stock_balances_location_id ON wms.stock_balances (location_id)
-- next
CREATE INDEX ix_stock_balances_lot_id ON wms.stock_balances (lot_id)
-- next
CREATE INDEX ix_stock_balances_lpn_id ON wms.stock_balances (lpn_id)
-- next
CREATE INDEX ix_stock_balances_receipt_line_id ON wms.stock_balances (receipt_line_id)
-- next
CREATE INDEX ix_stock_balances_sample_id ON wms.stock_balances (sample_id)
-- next
CREATE INDEX ix_stock_balances_sku_id ON wms.stock_balances (sku_id)
-- next
CREATE INDEX ix_stock_balances_stock_status ON wms.stock_balances (stock_status)
-- next
CREATE INDEX ix_stock_balances_warehouse_id ON wms.stock_balances (warehouse_id)
-- next
CREATE INDEX ix_stock_candidates ON wms.stock_balances (warehouse_id, sku_id, layer_id) WHERE stock_status = 'AVAILABLE' AND on_hand > committed
-- next
CREATE UNIQUE INDEX uq_stock_live_serial ON wms.stock_balances (serial_id) WHERE serial_id IS NOT NULL AND on_hand > 0
-- next
CREATE TABLE wms.stock_reservations (
	id BIGSERIAL NOT NULL,
	warehouse_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	sales_line_id BIGINT,
	transfer_line_id BIGINT,
	qty NUMERIC NOT NULL,
	released NUMERIC(24, 6) DEFAULT '0' NOT NULL,
	fulfilled NUMERIC(24, 6) DEFAULT '0' NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_stock_reservations PRIMARY KEY (id),
	CONSTRAINT ck_stock_reservations_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT fk_stock_reservations_sales_line_id_warehouse_id_sku_id FOREIGN KEY(sales_line_id, warehouse_id, sku_id) REFERENCES wms.sales_order_lines (id, warehouse_id, sku_id),
	CONSTRAINT fk_stock_reservations_transfer_line_id_warehouse_id_sku_id FOREIGN KEY(transfer_line_id, warehouse_id, sku_id) REFERENCES wms.transfer_lines (id, warehouse_id, sku_id),
	CONSTRAINT ck_stock_reservations_source CHECK (num_nonnulls(sales_line_id, transfer_line_id) = 1),
	CONSTRAINT ck_stock_reservations_progress CHECK (released >= 0 AND fulfilled >= 0 AND released + fulfilled <= qty),
	CONSTRAINT uq_stock_reservations_id_warehouse_id_sku_id UNIQUE (id, warehouse_id, sku_id),
	CONSTRAINT fk_stock_reservations_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id),
	CONSTRAINT fk_stock_reservations_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id)
)
-- next
CREATE INDEX ix_reservation_open ON wms.stock_reservations (warehouse_id, sku_id, expires_at) WHERE released + fulfilled < qty
-- next
CREATE INDEX ix_stock_reservations_sales_line_id ON wms.stock_reservations (sales_line_id)
-- next
CREATE INDEX ix_stock_reservations_sku_id ON wms.stock_reservations (sku_id)
-- next
CREATE INDEX ix_stock_reservations_transfer_line_id ON wms.stock_reservations (transfer_line_id)
-- next
CREATE INDEX ix_stock_reservations_warehouse_id ON wms.stock_reservations (warehouse_id)
-- next
CREATE TABLE wms.allocations (
	id BIGSERIAL NOT NULL,
	reservation_id BIGINT NOT NULL,
	position_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	origin_position_id BIGINT NOT NULL,
	qty NUMERIC NOT NULL,
	status TEXT DEFAULT 'ALLOCATED' NOT NULL,
	CONSTRAINT pk_allocations PRIMARY KEY (id),
	CONSTRAINT ck_allocations_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT ck_allocations_status CHECK (status IN ('ALLOCATED', 'STAGED', 'CONSUMED', 'RELEASED')),
	CONSTRAINT fk_allocations_reservation_id_warehouse_id_sku_id FOREIGN KEY(reservation_id, warehouse_id, sku_id) REFERENCES wms.stock_reservations (id, warehouse_id, sku_id),
	CONSTRAINT fk_allocations_position_id_warehouse_id_sku_id FOREIGN KEY(position_id, warehouse_id, sku_id) REFERENCES wms.stock_balances (id, warehouse_id, sku_id),
	CONSTRAINT fk_allocations_origin_position_id_warehouse_id_sku_id FOREIGN KEY(origin_position_id, warehouse_id, sku_id) REFERENCES wms.stock_balances (id, warehouse_id, sku_id),
	CONSTRAINT uq_allocations_id_warehouse_id_sku_id UNIQUE (id, warehouse_id, sku_id),
	CONSTRAINT fk_allocations_reservation_id FOREIGN KEY(reservation_id) REFERENCES wms.stock_reservations (id),
	CONSTRAINT fk_allocations_position_id FOREIGN KEY(position_id) REFERENCES wms.stock_balances (id),
	CONSTRAINT fk_allocations_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id),
	CONSTRAINT fk_allocations_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id),
	CONSTRAINT fk_allocations_origin_position_id FOREIGN KEY(origin_position_id) REFERENCES wms.stock_balances (id)
)
-- next
CREATE INDEX ix_allocations_origin_position_id ON wms.allocations (origin_position_id)
-- next
CREATE INDEX ix_allocations_position_id ON wms.allocations (position_id)
-- next
CREATE INDEX ix_allocations_reservation_id ON wms.allocations (reservation_id)
-- next
CREATE INDEX ix_allocations_sku_id ON wms.allocations (sku_id)
-- next
CREATE INDEX ix_allocations_warehouse_id ON wms.allocations (warehouse_id)
-- next
CREATE TABLE wms.pick_confirmations (
	id BIGSERIAL NOT NULL,
	allocation_id BIGINT NOT NULL,
	wave_id BIGINT,
	sales_line_id BIGINT NOT NULL,
	sales_order_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	sku_id BIGINT NOT NULL,
	staging_location_id BIGINT NOT NULL,
	qty NUMERIC NOT NULL,
	staged_allocation_id BIGINT,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_pick_confirmations PRIMARY KEY (id),
	CONSTRAINT fk_pick_confirmations_warehouse_id_staging_location_id FOREIGN KEY(warehouse_id, staging_location_id) REFERENCES wms.locations (warehouse_id, id),
	CONSTRAINT ck_pick_confirmations_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT fk_pick_confirmations_allocation_id_warehouse_id_sku_id FOREIGN KEY(allocation_id, warehouse_id, sku_id) REFERENCES wms.allocations (id, warehouse_id, sku_id),
	CONSTRAINT fk_pick_confirmations_staged_allocation_id_warehouse_id_sku_id FOREIGN KEY(staged_allocation_id, warehouse_id, sku_id) REFERENCES wms.allocations (id, warehouse_id, sku_id),
	CONSTRAINT fk_pick_confirmations_sales_line_id_sales_order_id_ware_bcc5 FOREIGN KEY(sales_line_id, sales_order_id, warehouse_id, sku_id) REFERENCES wms.sales_order_lines (id, order_id, warehouse_id, sku_id),
	CONSTRAINT fk_pick_confirmations_wave_id_sales_line_id FOREIGN KEY(wave_id, sales_line_id) REFERENCES wms.wave_lines (wave_id, sales_line_id),
	CONSTRAINT uq_pick_confirmations_id_sales_order_id_warehouse_id UNIQUE (id, sales_order_id, warehouse_id),
	CONSTRAINT fk_pick_confirmations_wave_id FOREIGN KEY(wave_id) REFERENCES wms.waves (id),
	CONSTRAINT fk_pick_confirmations_sales_line_id FOREIGN KEY(sales_line_id) REFERENCES wms.sales_order_lines (id),
	CONSTRAINT fk_pick_confirmations_sales_order_id FOREIGN KEY(sales_order_id) REFERENCES wms.sales_orders (id),
	CONSTRAINT fk_pick_confirmations_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id),
	CONSTRAINT fk_pick_confirmations_sku_id FOREIGN KEY(sku_id) REFERENCES wms.skus (id)
)
-- next
CREATE INDEX ix_pick_confirmations_allocation_id ON wms.pick_confirmations (allocation_id)
-- next
CREATE INDEX ix_pick_confirmations_sales_line_id ON wms.pick_confirmations (sales_line_id)
-- next
CREATE INDEX ix_pick_confirmations_sales_order_id ON wms.pick_confirmations (sales_order_id)
-- next
CREATE INDEX ix_pick_confirmations_sku_id ON wms.pick_confirmations (sku_id)
-- next
CREATE INDEX ix_pick_confirmations_staged_allocation_id ON wms.pick_confirmations (staged_allocation_id)
-- next
CREATE INDEX ix_pick_confirmations_staging_location_id ON wms.pick_confirmations (staging_location_id)
-- next
CREATE INDEX ix_pick_confirmations_warehouse_id ON wms.pick_confirmations (warehouse_id)
-- next
CREATE INDEX ix_pick_confirmations_wave_id ON wms.pick_confirmations (wave_id)
-- next
CREATE TABLE wms.package_items (
	id BIGSERIAL NOT NULL,
	package_id BIGINT NOT NULL,
	pick_id BIGINT NOT NULL,
	sales_order_id BIGINT NOT NULL,
	warehouse_id BIGINT NOT NULL,
	qty NUMERIC NOT NULL,
	CONSTRAINT pk_package_items PRIMARY KEY (id),
	CONSTRAINT ck_package_items_qty_positive CHECK (qty > 0 AND qty < 1e18 AND qty = round(qty, 6)),
	CONSTRAINT fk_package_items_package_id_sales_order_id_warehouse_id FOREIGN KEY(package_id, sales_order_id, warehouse_id) REFERENCES wms.packages (id, sales_order_id, warehouse_id),
	CONSTRAINT fk_package_items_pick_id_sales_order_id_warehouse_id FOREIGN KEY(pick_id, sales_order_id, warehouse_id) REFERENCES wms.pick_confirmations (id, sales_order_id, warehouse_id),
	CONSTRAINT uq_package_items_package_id_pick_id UNIQUE (package_id, pick_id),
	CONSTRAINT fk_package_items_package_id FOREIGN KEY(package_id) REFERENCES wms.packages (id),
	CONSTRAINT fk_package_items_pick_id FOREIGN KEY(pick_id) REFERENCES wms.pick_confirmations (id),
	CONSTRAINT fk_package_items_sales_order_id FOREIGN KEY(sales_order_id) REFERENCES wms.sales_orders (id),
	CONSTRAINT fk_package_items_warehouse_id FOREIGN KEY(warehouse_id) REFERENCES wms.warehouses (id)
)
-- next
CREATE INDEX ix_package_items_package_id ON wms.package_items (package_id)
-- next
CREATE INDEX ix_package_items_pick_id ON wms.package_items (pick_id)
-- next
CREATE INDEX ix_package_items_sales_order_id ON wms.package_items (sales_order_id)
-- next
CREATE INDEX ix_package_items_warehouse_id ON wms.package_items (warehouse_id)
-- next
CREATE TABLE wms.posting_requests (
	request_key TEXT NOT NULL,
	kind TEXT NOT NULL,
	actor_id BIGINT NOT NULL,
	input JSONB NOT NULL,
	result JSONB,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_posting_requests PRIMARY KEY (request_key),
	CONSTRAINT fk_posting_requests_actor_id FOREIGN KEY(actor_id) REFERENCES wms.users (id)
)
-- next
CREATE INDEX ix_posting_requests_actor_id ON wms.posting_requests (actor_id)
-- next
CREATE TABLE wms.stock_postings (
	id BIGSERIAL NOT NULL,
	request_key TEXT NOT NULL,
	kind TEXT NOT NULL,
	actor_id BIGINT NOT NULL,
	receipt_line_id BIGINT,
	qc_id BIGINT,
	putaway_id BIGINT,
	pick_id BIGINT,
	package_item_id BIGINT,
	dispatch_line_id BIGINT,
	adjustment_id BIGINT,
	observation_id BIGINT,
	sample_id BIGINT,
	loan_id BIGINT,
	reversal_of BIGINT,
	posted_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_stock_postings PRIMARY KEY (id),
	CONSTRAINT ck_stock_postings_source_kind CHECK ((kind = 'RECEIPT' AND receipt_line_id IS NOT NULL) OR (kind = 'QC' AND qc_id IS NOT NULL) OR (kind = 'PUTAWAY' AND putaway_id IS NOT NULL) OR (kind = 'PICK' AND pick_id IS NOT NULL) OR (kind = 'SHIP' AND package_item_id IS NOT NULL) OR (kind = 'DISPATCH' AND dispatch_line_id IS NOT NULL) OR (kind = 'ADJUST' AND adjustment_id IS NOT NULL) OR (kind = 'COUNT' AND observation_id IS NOT NULL) OR (kind = 'SAMPLE' AND sample_id IS NOT NULL) OR (kind = 'LOAN' AND loan_id IS NOT NULL) OR (kind = 'LOAN_RETURN' AND loan_id IS NOT NULL) OR (kind = 'REVERSE' AND reversal_of IS NOT NULL) OR (kind = 'MOVE' AND num_nonnulls(receipt_line_id, qc_id, putaway_id, pick_id, package_item_id, dispatch_line_id, adjustment_id, observation_id, sample_id, loan_id, reversal_of) = 0)),
	CONSTRAINT ck_stock_postings_single_source CHECK (num_nonnulls(receipt_line_id, qc_id, putaway_id, pick_id, package_item_id, dispatch_line_id, adjustment_id, observation_id, sample_id, loan_id, reversal_of) <= 1),
	CONSTRAINT uq_stock_postings_request_key UNIQUE (request_key),
	CONSTRAINT fk_stock_postings_request_key FOREIGN KEY(request_key) REFERENCES wms.posting_requests (request_key),
	CONSTRAINT fk_stock_postings_actor_id FOREIGN KEY(actor_id) REFERENCES wms.users (id),
	CONSTRAINT fk_stock_postings_receipt_line_id FOREIGN KEY(receipt_line_id) REFERENCES wms.receipt_lines (id),
	CONSTRAINT fk_stock_postings_qc_id FOREIGN KEY(qc_id) REFERENCES wms.qc_decisions (id),
	CONSTRAINT fk_stock_postings_putaway_id FOREIGN KEY(putaway_id) REFERENCES wms.putaway_tasks (id),
	CONSTRAINT fk_stock_postings_pick_id FOREIGN KEY(pick_id) REFERENCES wms.pick_confirmations (id),
	CONSTRAINT fk_stock_postings_package_item_id FOREIGN KEY(package_item_id) REFERENCES wms.package_items (id),
	CONSTRAINT fk_stock_postings_dispatch_line_id FOREIGN KEY(dispatch_line_id) REFERENCES wms.dispatch_lines (id),
	CONSTRAINT fk_stock_postings_adjustment_id FOREIGN KEY(adjustment_id) REFERENCES wms.adjustments (id),
	CONSTRAINT fk_stock_postings_observation_id FOREIGN KEY(observation_id) REFERENCES wms.count_observations (id),
	CONSTRAINT fk_stock_postings_sample_id FOREIGN KEY(sample_id) REFERENCES wms.sample_records (id),
	CONSTRAINT fk_stock_postings_loan_id FOREIGN KEY(loan_id) REFERENCES wms.sample_loans (id),
	CONSTRAINT fk_stock_postings_reversal_of FOREIGN KEY(reversal_of) REFERENCES wms.stock_postings (id)
)
-- next
CREATE INDEX ix_stock_postings_actor_id ON wms.stock_postings (actor_id)
-- next
CREATE INDEX ix_stock_postings_adjustment_id ON wms.stock_postings (adjustment_id)
-- next
CREATE INDEX ix_stock_postings_dispatch_line_id ON wms.stock_postings (dispatch_line_id)
-- next
CREATE INDEX ix_stock_postings_loan_id ON wms.stock_postings (loan_id)
-- next
CREATE INDEX ix_stock_postings_observation_id ON wms.stock_postings (observation_id)
-- next
CREATE INDEX ix_stock_postings_package_item_id ON wms.stock_postings (package_item_id)
-- next
CREATE INDEX ix_stock_postings_pick_id ON wms.stock_postings (pick_id)
-- next
CREATE INDEX ix_stock_postings_putaway_id ON wms.stock_postings (putaway_id)
-- next
CREATE INDEX ix_stock_postings_qc_id ON wms.stock_postings (qc_id)
-- next
CREATE INDEX ix_stock_postings_receipt_line_id ON wms.stock_postings (receipt_line_id)
-- next
CREATE INDEX ix_stock_postings_reversal_of ON wms.stock_postings (reversal_of)
-- next
CREATE INDEX ix_stock_postings_sample_id ON wms.stock_postings (sample_id)
-- next
CREATE TABLE wms.stock_ledger (
	posting_id BIGINT NOT NULL,
	line_no INTEGER NOT NULL,
	position_id BIGINT NOT NULL,
	delta NUMERIC(24, 6) NOT NULL,
	entered_qty NUMERIC NOT NULL,
	entered_uom TEXT NOT NULL,
	conversion NUMERIC NOT NULL,
	CONSTRAINT pk_stock_ledger PRIMARY KEY (posting_id, line_no),
	CONSTRAINT ck_stock_ledger_quantity CHECK (abs(delta) > 0 AND abs(delta) < 'Infinity'::numeric AND entered_qty * conversion = abs(delta) AND conversion > 0),
	CONSTRAINT fk_stock_ledger_posting_id FOREIGN KEY(posting_id) REFERENCES wms.stock_postings (id),
	CONSTRAINT fk_stock_ledger_position_id FOREIGN KEY(position_id) REFERENCES wms.stock_balances (id),
	CONSTRAINT fk_stock_ledger_entered_uom FOREIGN KEY(entered_uom) REFERENCES wms.uoms (code)
)
-- next
CREATE INDEX ix_stock_ledger_entered_uom ON wms.stock_ledger (entered_uom)
-- next
CREATE INDEX ix_stock_ledger_position_id ON wms.stock_ledger (position_id)
-- next
CREATE TABLE wms.dispatch_allocations (
	posting_id BIGINT NOT NULL,
	allocation_id BIGINT NOT NULL,
	CONSTRAINT pk_dispatch_allocations PRIMARY KEY (posting_id, allocation_id),
	CONSTRAINT fk_dispatch_allocations_posting_id FOREIGN KEY(posting_id) REFERENCES wms.stock_postings (id),
	CONSTRAINT fk_dispatch_allocations_allocation_id FOREIGN KEY(allocation_id) REFERENCES wms.allocations (id)
)
-- next
CREATE INDEX ix_dispatch_allocations_allocation_id ON wms.dispatch_allocations (allocation_id)
-- next
CREATE TABLE wms.audit_log (
	id BIGSERIAL NOT NULL,
	actor_id BIGINT,
	actor_type TEXT DEFAULT 'USER' NOT NULL,
	action TEXT NOT NULL,
	entity TEXT NOT NULL,
	entity_id TEXT NOT NULL,
	request_id TEXT NOT NULL,
	changes JSONB NOT NULL,
	occurred_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_audit_log PRIMARY KEY (id),
	CONSTRAINT ck_audit_log_actor CHECK ((actor_type = 'USER' AND actor_id IS NOT NULL) OR (actor_type = 'SYSTEM' AND actor_id IS NULL)),
	CONSTRAINT fk_audit_log_actor_id FOREIGN KEY(actor_id) REFERENCES wms.users (id)
)
-- next
CREATE INDEX ix_audit_entity ON wms.audit_log (entity, entity_id, occurred_at)
-- next
CREATE INDEX ix_audit_log_actor_id ON wms.audit_log (actor_id)
-- next
CREATE INDEX ix_audit_log_request_id ON wms.audit_log (request_id)
