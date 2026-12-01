# Production-Grade WMS Database Model Redesign Plan

## Goal Description

Redesign the backend database models (`backend/app/modules/*/model.py`) from scratch into a **production-grade, normalized (3NF), referentially sound Warehouse Management System (WMS) schema** on **PostgreSQL 15+ / SQLAlchemy 2.0**.

The redesign replaces the current fragmented and error-prone schema with an industry-standard WMS architecture featuring:
- **Strict Acyclic Dependency Graph (DAG)** across modules (zero circular foreign keys).
- **Multi-Warehouse Isolation** enforced at the database level via composite foreign keys `(warehouse_id, location_id)`.
- **Immutable Double-Entry / Append-Only Stock Ledger** paired with a **real-time Stock Balance** projection (`NULLS NOT DISTINCT` for nullable `lot_id` / `lpn_id`, optimistic locking, and `CHECK` constraints).
- **Separated Logical Reservations vs. Physical Allocations** for Accurate Available-to-Promise (ATP) and concurrency-safe picking.
- **Full End-to-End Warehouse Workflows**: Multi-UOM & Barcodes, ASN -> Goods Receipt -> QC -> Putaway (with LPNs), Wave -> Pick -> Pack -> Ship, Internal/Inter-Warehouse Transfers, Cycle Counting, RMA/Returns, Sample Vault, and structured JSONB Audit Logs.

---

## Audit of Current Model Files (Critical Defects Found)

Analysis of the 9 existing `model.py` files (`auth`, `warehouses`, `catalog`, `partners`, `inventory`, `inbound`, `outbound`, `samples`, `audit`) revealed the following structural and data-integrity defects:

> [!CAUTION]
> **Critical Integrity Bugs in Current Models**
> 1. **Broken Unique Constraint on `stock_balances`** ([inventory/model.py](file:///d:/Coding/Project/wms-app/backend/app/modules/inventory/model.py#L112-L115)): `UniqueConstraint("location_id", "product_id", "lot_id", "status")` lacks `postgresql_nulls_not_distinct=True`. For non-lot items (`lot_id IS NULL`), PostgreSQL allows duplicate balance rows for the exact same bin and SKU.
> 2. **Missing Foreign Key on `user_warehouses.warehouse_id`** ([auth/model.py](file:///d:/Coding/Project/wms-app/backend/app/modules/auth/model.py#L20-L25)): Orphaned warehouse IDs can be assigned to users.
> 3. **Cross-Warehouse Corruption Risk**: `locations.parent_id`, `stock_balances`, `goods_receipts`, `pick_tasks`, `shipments`, and `sample_records` store both `warehouse_id` and `location_id` without composite FKs, allowing a record in Warehouse A to reference a bin in Warehouse B.
> 4. **Zero `CHECK` Constraints**: Nothing prevents `on_hand_qty < 0`, `reserved_qty > on_hand_qty`, `ordered_qty <= 0`, or `accepted_qty + rejected_qty > received_qty` at the DB level.
> 5. **Inverted Outbound Cardinality** ([outbound/model.py](file:///d:/Coding/Project/wms-app/backend/app/modules/outbound/model.py#L146-L157)): `Shipment` has a non-null `pick_task_id`, forcing 1-to-1/many-to-1 instead of supporting multi-pick consolidation, packing/cartons, or partial shipments.
> 6. **Rigid 1:1 Inbound Putaway & Receipt** ([inbound/model.py](file:///d:/Coding/Project/wms-app/backend/app/modules/inbound/model.py#L91-L188)): `GoodsReceipt` requires `purchase_order_id` (cannot receive RMAs or transfers), and `PutawayTask` requires `receipt_line_id` (cannot split a receipt line across bins or put away returns).
> 7. **Cycle Count Blind-Spot** ([inventory/model.py](file:///d:/Coding/Project/wms-app/backend/app/modules/inventory/model.py#L237-L256)): `CycleCountItem` only references `stock_balance_id`, making it impossible to record unexpected stock found in an empty bin.
> 8. **Missing Core WMS Capabilities**: No UOM conversions, no multi-barcode/GTIN support, no LPN/pallet tracking, no serial number tracking, no ASN, no Wave/Pack stages, no Stock Transfers, no Inventory Adjustments, and no RMA/Returns.

---

## User Review Required & Open Questions

> [!IMPORTANT]
> **Please review and confirm the following architectural decisions before implementation:**
> 1. **PostgreSQL 15+ Requirement**: The redesign uses `postgresql_nulls_not_distinct=True` on unique constraints, `JSONB` for audit diffs/metadata, and `GENERATED ALWAYS AS` (or strict `CHECK` constraints) for computed columns. Please confirm your target DB is **PostgreSQL 15+**.
> 2. **Scope of New Modules/Tables**:
>    - Should we add **LPN (License Plate / Pallet) tracking**, **Serial Number tracking**, **Wave/Pack**, **Stock Transfers**, and **RMA/Returns** now in the schema, or keep any of them out of scope for Phase 1?
>    - *Recommendation*: Include all of them in the clean ERD so the schema is future-proof and doesn't require painful migrations later.
> 3. **Existing Data / Migration Strategy**: Since you requested a redesign from scratch ("don't base old code"), do you want a **clean-slate Alembic migration** (drop/recreate or fresh baseline) rather than incremental data migration from the old tables?
> 4. **Module Layout**: Keep the existing 9 modules (`auth`, `warehouses`, `catalog`, `partners`, `inventory`, `inbound`, `outbound`, `samples`, `audit`) and place Transfers/Adjustments in `inventory`, Carriers/Addresses in `partners`, ASN/LPN/Putaway in `inbound` (or `inventory` for LPN), and Waves/Packages/RMA in `outbound` (or a dedicated `returns` module)?

---

## Target Architecture: Acyclic Module Dependency Graph (DAG)

To guarantee **zero circular dependencies** in both SQLAlchemy models and PostgreSQL DDL, modules are organized into 5 strict dependency tiers. Foreign keys may only point **downward** (to the same tier or a lower tier):

```mermaid
flowchart TD
    T0["Tier 0: Auth & Warehouses<br/>(users, refresh_tokens, warehouses, zones, locations, user_warehouses)"]
    T1["Tier 1: Master Data<br/>(categories, products, product_uoms, product_barcodes, partners, partner_addresses, carriers)"]
    T2["Tier 2: Inventory Core<br/>(lots, serial_numbers, license_plates, stock_balances, stock_ledger,<br/>stock_reservations, inventory_allocations, stock_transfers, inventory_adjustments, cycle_counts)"]
    T3A["Tier 3A: Inbound<br/>(purchase_orders, asns, goods_receipts, qc_inspections, putaway_tasks)"]
    T3B["Tier 3B: Outbound & Returns<br/>(sales_orders, waves, pick_tasks, packages, shipments, rma_orders)"]
    T4["Tier 4: Specialized & Audit<br/>(sample_records, sample_loans, audit_logs)"]

    T4 --> T3A
    T4 --> T3B
    T4 --> T2
    T3A --> T2
    T3B --> T2
    T2 --> T1
    T2 --> T0
    T1 --> T0
    T3A --> T1
    T3A --> T0
    T3B --> T1
    T3B --> T0
```

> [!NOTE]
> **How Circular Dependencies Are Eliminated**:
> - `stock_ledger` and `putaway_tasks` use `(reference_type, reference_id)` for polymorphic links to `PO`, `GRN`, `SO`, `TRANSFER`, `RMA`, or `CYCLE_COUNT` instead of bidirectional FKs.
> - `lots` only depends on `products` and `partners` (Tier 1), never on `goods_receipts` (Tier 3A).
> - `license_plates` (LPNs) live in Tier 2 (`inventory`) and reference `warehouses`/`locations`, so both `inbound` and `outbound` reference LPNs cleanly.

---

## Detailed ERD & Schema Design

### 1. Tier 0 & Tier 1: Identity, Spatial Hierarchy, Catalog & Partners

```mermaid
erDiagram
    users ||--o{ refresh_tokens : "has"
    users ||--o{ user_warehouses : "assigned"
    warehouses ||--o{ user_warehouses : "grants_access"
    warehouses ||--o{ zones : "contains"
    warehouses ||--o{ locations : "owns"
    zones ||--o{ locations : "groups"
    locations ||--o{ locations : "parent_bin"

    categories ||--o{ categories : "parent_category"
    categories ||--o{ products : "classifies"
    products ||--o{ product_uoms : "defines"
    products ||--o{ product_barcodes : "identified_by"
    product_uoms ||--o{ product_barcodes : "maps_uom"

    partners ||--o{ partner_addresses : "has"
```

#### Key Tables & Constraints
- **`users`**: `id (PK)`, `email (UK)`, `password_hash`, `full_name`, `role`, `is_active`, `token_version`, `failed_login_attempts`, `locked_until`, `last_login_at`, `created_at`, `updated_at`.
- **`user_warehouses`**: `user_id (PK, FK -> users.id CASCADE)`, `warehouse_id (PK, FK -> warehouses.id CASCADE)`, `role_override (nullable)`, `assigned_at`. *(Fixes missing FK).*
- **`refresh_tokens`**: `jti (PK)`, `user_id (FK -> users.id CASCADE)`, `expires_at`, `revoked_at`, `replaced_by_jti`, `created_at`.
- **`warehouses`**: `id (PK)`, `code (UK)`, `name`, `address`, `timezone`, `is_active`, `created_at`, `updated_at`.
- **`zones`**: `id (PK)`, `warehouse_id (FK -> warehouses.id RESTRICT)`, `code`, `name`, `zone_type` (`RECEIVING`, `STORAGE`, `PICKING`, `PACKING`, `STAGING`, `DOCK`, `QC_HOLD`, `QUARANTINE`, `SAMPLE_VAULT`, `SCRAP`), `temperature_control` (`AMBIENT`, `CHILLED`, `FROZEN`), `is_active`. `UK(warehouse_id, code)`, `UK(warehouse_id, id)` for composite FK.
- **`locations`**: `id (PK)`, `warehouse_id`, `zone_id`, `parent_id`, `code`, `name`, `barcode (UK)`, `location_type` (`AISLE`, `RACK`, `SHELF`, `BIN`, `DOCK_DOOR`, `STAGING_LANE`, `FLOOR`), `status` (`ACTIVE`, `HOLD`, `BLOCKED`, `INACTIVE`), `can_store_inventory`, `allow_mixed_skus`, `allow_mixed_lots`, `pick_sequence (int)`, `putaway_sequence (int)`, `max_weight_kg`, `max_volume_cm3`, `is_active`.
  - **Composite FKs**: `(warehouse_id, zone_id) -> zones(warehouse_id, id)`, `(warehouse_id, parent_id) -> locations(warehouse_id, id)`.
  - **Unique**: `UK(warehouse_id, code)`, `UK(warehouse_id, id)`.
- **`categories`**: `id (PK)`, `parent_id (FK -> categories.id SET NULL)`, `code (UK)`, `name`, `description`, `is_active`.
- **`products`**: `id (PK)`, `sku (UK)`, `name`, `description`, `category_id (FK -> categories.id SET NULL)`, `base_uom` (e.g. `PCS`, `KG`, `L`), `cost_price`, `unit_price`, `reorder_point`, `weight_kg`, `length_cm`, `width_cm`, `height_cm`, `storage_condition`, `shelf_life_days`, `requires_lot`, `requires_serial`, `requires_qc`, `is_active`, `created_at`, `updated_at`. `CHECK (cost_price >= 0 AND unit_price >= 0 AND reorder_point >= 0)`.
- **`product_uoms`**: `id (PK)`, `product_id (FK -> products.id CASCADE)`, `uom_code` (`PCS`, `BOX`, `CASE`, `PALLET`), `conversion_factor` (`Numeric(18,6) CHECK > 0`), `is_base_uom`, `weight_kg`, `length_cm`, `width_cm`, `height_cm`. `UK(product_id, uom_code)`.
- **`product_barcodes`**: `id (PK)`, `product_id (FK -> products.id CASCADE)`, `product_uom_id (FK -> product_uoms.id CASCADE)`, `barcode (UK)`, `barcode_type` (`EAN13`, `UPC`, `GTIN14`, `INTERNAL`), `is_primary`.
- **`partners`**: `id (PK)`, `code (UK)`, `partner_type` (`SUPPLIER`, `CUSTOMER`, `CARRIER`, `BOTH`), `name`, `tax_id`, `email`, `phone`, `payment_terms`, `is_active`, `created_at`, `updated_at`.
- **`partner_addresses`**: `id (PK)`, `partner_id (FK -> partners.id CASCADE)`, `address_type` (`BILLING`, `SHIPPING`, `RETURN`), `label`, `line1`, `line2`, `city`, `state`, `postal_code`, `country`, `is_default`.

---

### 2. Tier 2: Inventory Core, Ledger, Reservations, Transfers & Cycle Counts

```mermaid
erDiagram
    products ||--o{ lots : "tracks"
    partners ||--o{ lots : "supplies"
    products ||--o{ serial_numbers : "tracks"
    lots ||--o{ serial_numbers : "contains"
    warehouses ||--o{ license_plates : "hosts"
    locations ||--o{ license_plates : "holds"

    locations ||--o{ stock_balances : "stores"
    products ||--o{ stock_balances : "stocked_in"
    lots ||--o{ stock_balances : "lot_balance"
    license_plates ||--o{ stock_balances : "lpn_balance"

    stock_balances ||--o{ inventory_allocations : "allocates"
    stock_reservations ||--o{ inventory_allocations : "fulfilled_by"

    warehouses ||--o{ stock_transfers : "source_dest"
    stock_transfers ||--|{ stock_transfer_lines : "contains"
    warehouses ||--o{ inventory_adjustments : "scopes"
    inventory_adjustments ||--|{ inventory_adjustment_lines : "contains"
    warehouses ||--o{ cycle_counts : "scopes"
    cycle_counts ||--|{ cycle_count_items : "counts"
```

#### Key Tables & Constraints
- **`lots`**: `id (PK)`, `product_id (FK -> products.id RESTRICT)`, `supplier_id (FK -> partners.id SET NULL)`, `lot_number`, `supplier_lot_number`, `manufactured_date`, `expiry_date`, `qc_status` (`PENDING`, `PASSED`, `HOLD`, `REJECTED`, `EXPIRED`), `is_active`, `created_at`. `UK(product_id, lot_number)`, `CHECK (expiry_date IS NULL OR manufactured_date IS NULL OR expiry_date >= manufactured_date)`.
- **`serial_numbers`**: `id (PK)`, `product_id (FK -> products.id RESTRICT)`, `lot_id (FK -> lots.id SET NULL)`, `serial_number`, `current_warehouse_id`, `current_location_id`, `lpn_id (FK -> license_plates.id SET NULL)`, `status` (`IN_STOCK`, `ALLOCATED`, `SHIPPED`, `RETURNED`, `SCRAPPED`), `created_at`. `UK(product_id, serial_number)`.
- **`license_plates`** (LPNs / Pallets / Totes): `id (PK)`, `lpn_code (UK)`, `warehouse_id`, `location_id`, `parent_lpn_id (FK -> license_plates.id SET NULL)`, `lpn_type` (`PALLET`, `TOTE`, `CARTON`), `status` (`RECEIVING`, `STORED`, `STAGED`, `SHIPPED`, `CLOSED`), `created_at`. Composite FK `(warehouse_id, location_id) -> locations(warehouse_id, id)`.
- **`stock_balances`**: `id (PK)`, `warehouse_id`, `location_id`, `product_id (FK -> products.id RESTRICT)`, `lot_id (FK -> lots.id RESTRICT, nullable)`, `lpn_id (FK -> license_plates.id RESTRICT, nullable)`, `status` (`AVAILABLE`, `QC_HOLD`, `QUARANTINE`, `DAMAGED`), `on_hand_qty (Numeric(18,4))`, `reserved_qty (Numeric(18,4))`, `version (int, optimistic lock)`, `last_counted_at`, `updated_at`.
  - **Unique (`NULLS NOT DISTINCT`)**: `UniqueConstraint("location_id", "product_id", "lot_id", "lpn_id", "status", postgresql_nulls_not_distinct=True)`.
  - **Composite FK**: `(warehouse_id, location_id) -> locations(warehouse_id, id)`.
  - **Checks**: `CHECK (on_hand_qty >= 0)`, `CHECK (reserved_qty >= 0)`, `CHECK (reserved_qty <= on_hand_qty)`.
- **`stock_ledger`** (Append-Only Immutable): `id (PK)`, `transaction_group_id (UUID, indexed)`, `warehouse_id`, `location_id`, `product_id`, `lot_id`, `lpn_id`, `stock_status`, `movement_type` (`RECEIPT`, `PUTAWAY_OUT`, `PUTAWAY_IN`, `TRANSFER_OUT`, `TRANSFER_IN`, `PICK`, `SHIP`, `ADJUSTMENT`, `CYCLE_COUNT`, `RMA_IN`, `SCRAP`), `reference_type`, `reference_code`, `reference_id`, `qty_change (Numeric(18,4))`, `balance_after (Numeric(18,4))`, `uom_code`, `performed_by (FK -> users.id RESTRICT)`, `note`, `created_at`. `CHECK (qty_change <> 0)`.
- **`stock_reservations`** (Logical Order-Level Hold): `id (PK)`, `warehouse_id (FK -> warehouses.id RESTRICT)`, `product_id (FK -> products.id RESTRICT)`, `reference_type` (`SALES_ORDER`, `TRANSFER_ORDER`), `reference_line_id (UUID)`, `reserved_qty`, `fulfilled_qty`, `status` (`ACTIVE`, `PARTIAL`, `FULFILLED`, `RELEASED`, `EXPIRED`), `expires_at`, `created_at`. `CHECK (reserved_qty > 0 AND fulfilled_qty >= 0 AND fulfilled_qty <= reserved_qty)`.
- **`inventory_allocations`** (Physical Bin/Lot/LPN Commitment): `id (PK)`, `reservation_id (FK -> stock_reservations.id SET NULL)`, `stock_balance_id (FK -> stock_balances.id RESTRICT)`, `allocated_qty`, `picked_qty`, `status` (`ALLOCATED`, `PICKED`, `SHORTED`, `RELEASED`), `created_at`. `CHECK (allocated_qty > 0 AND picked_qty >= 0 AND picked_qty <= allocated_qty)`.
- **`stock_transfers` & `stock_transfer_lines`**: Supports both intra-warehouse and inter-warehouse transfers (`DRAFT`, `RELEASED`, `IN_TRANSIT`, `RECEIVED`, `CANCELLED`), with `from_warehouse_id`, `to_warehouse_id`, `from_location_id`, `to_location_id`, `product_id`, `lot_id`, `requested_qty`, `shipped_qty`, `received_qty`.
- **`inventory_adjustments` & `inventory_adjustment_lines`**: Formal workflow (`DRAFT`, `PENDING_APPROVAL`, `APPROVED`, `REJECTED`) with `reason_code` (`DAMAGE`, `SHRINKAGE`, `FOUND`, `EXPIRY`, `RECLASSIFY`), `approved_by`, and exact `(location_id, product_id, lot_id, lpn_id, qty_delta)`.
- **`cycle_counts` & `cycle_count_items`**: `cycle_counts` adds `count_type` (`BLIND`, `ABC`, `LOCATION`, `SPOT`) and `scheduled_at`. `cycle_count_items` references `(location_id, product_id, lot_id, lpn_id, stock_status)` + optional `stock_balance_id (SET NULL)` so unexpected stock found in empty bins can be recorded.

---

### 3. Tier 3A: Inbound (PO -> ASN -> Goods Receipt -> QC -> Putaway)

```mermaid
erDiagram
    partners ||--o{ purchase_orders : "supplier"
    warehouses ||--o{ purchase_orders : "destination"
    purchase_orders ||--|{ purchase_order_lines : "contains"
    purchase_orders ||--o{ asns : "pre_advised_by"
    asns ||--|{ asn_lines : "contains"
    asns ||--o{ goods_receipts : "received_as"
    purchase_orders ||--o{ goods_receipts : "received_against"
    goods_receipts ||--|{ goods_receipt_lines : "contains"
    goods_receipt_lines ||--o{ qc_inspections : "inspected_by"
    goods_receipt_lines ||--o{ putaway_tasks : "generates"
```

#### Key Tables & Constraints
- **`purchase_orders` & `purchase_order_lines`**: Statuses `DRAFT`, `ISSUED`, `PARTIALLY_RECEIVED`, `COMPLETED`, `CANCELLED`. Lines include `line_number`, `uom_code`, `ordered_qty > 0`, `received_qty >= 0`, `unit_price >= 0`.
- **`asns` & `asn_lines`** *(New)*: Advance Shipping Notices (`asn_code UK`, `po_id (nullable)`, `supplier_id`, `warehouse_id`, `carrier_id`, `tracking_number`, `expected_arrival_at`, `status`: `DRAFT`, `IN_TRANSIT`, `ARRIVED`, `CLOSED`).
- **`goods_receipts` & `goods_receipt_lines`**:
  - `receipt_type` (`PO`, `ASN`, `RMA`, `TRANSFER`, `UNSCHEDULED`) — `purchase_order_id`, `asn_id`, `rma_id` are all **nullable**!
  - Composite FK `(warehouse_id, receiving_location_id) -> locations(warehouse_id, id)`.
  - Lines include `lpn_id (nullable)`, `uom_code`, `received_qty > 0`, `accepted_qty >= 0`, `rejected_qty >= 0`, `CHECK (accepted_qty + rejected_qty <= received_qty)`.
- **`qc_inspections`** *(New)*: Decouples QC inspection history from receipt lines (`inspection_code`, `receipt_line_id`, `product_id`, `lot_id`, `sample_size`, `passed_qty`, `failed_qty`, `status`, `inspector_id`, `inspected_at`, `notes`).
- **`putaway_tasks`**: Supports **any** source (`receipt_line_id` nullable, `rma_line_id` nullable, `lpn_id` nullable), `product_id`, `lot_id`, `warehouse_id`, `from_location_id`, `suggested_location_id`, `to_location_id`, `qty > 0`, `priority`, `assigned_to`, `status` (`PENDING`, `IN_PROGRESS`, `COMPLETED`, `CANCELLED`), `created_at`, `completed_at`. Composite FKs for all locations against `warehouse_id`.

---

### 4. Tier 3B: Outbound (Sales Order -> Wave -> Pick -> Pack -> Ship) & Returns (RMA)

```mermaid
erDiagram
    partners ||--o{ sales_orders : "customer"
    warehouses ||--o{ sales_orders : "fulfills"
    sales_orders ||--|{ sales_order_lines : "contains"

    waves ||--o{ wave_orders : "batches"
    sales_orders ||--o{ wave_orders : "included_in"
    waves ||--o{ pick_tasks : "generates"

    pick_tasks ||--|{ pick_task_lines : "contains"
    sales_order_lines ||--o{ pick_task_lines : "fulfilled_by"
    inventory_allocations ||--o{ pick_task_lines : "sources"

    sales_orders ||--o{ packages : "packed_into"
    packages ||--|{ package_items : "contains"
    shipments ||--o{ packages : "dispatches"
    partners ||--o{ shipments : "carrier"

    partners ||--o{ rma_orders : "customer_returns"
    sales_orders ||--o{ rma_orders : "references"
    rma_orders ||--|{ rma_lines : "contains"
```

#### Key Tables & Constraints
- **`sales_orders` & `sales_order_lines`**: Statuses `DRAFT`, `CONFIRMED`, `ALLOCATED`, `PARTIALLY_PICKED`, `PICKED`, `PACKED`, `PARTIALLY_SHIPPED`, `SHIPPED`, `CANCELLED`. Includes `shipping_address_id (FK -> partner_addresses.id)`, `priority`, `requested_ship_date`. Lines track `ordered_qty > 0`, `reserved_qty`, `allocated_qty`, `picked_qty`, `shipped_qty`.
- **`waves` & `wave_orders`** *(New)*: `wave_code (UK)`, `warehouse_id`, `wave_type` (`BATCH`, `ZONE`, `SINGLE_ORDER`, `CARRIER`), `status` (`DRAFT`, `RELEASED`, `IN_PROGRESS`, `COMPLETED`, `CANCELLED`).
- **`pick_tasks` & `pick_task_lines`**: `pick_tasks` links to `wave_id (nullable)` and `sales_order_id (nullable, for multi-order batch picking)`. `pick_task_lines` links to `so_line_id`, `allocation_id (FK -> inventory_allocations.id RESTRICT)`, `from_location_id`, `to_staging_location_id`, `product_id`, `lot_id`, `lpn_id`, `requested_qty > 0`, `picked_qty >= 0`.
- **`packages` & `package_items`** *(New)*: Cartonization / Packing stage (`package_code (UK)`, `sales_order_id`, `shipment_id (nullable)`, `warehouse_id`, `package_type`, `weight_kg`, `length_cm`, `width_cm`, `height_cm`, `tracking_number`, `status`: `OPEN`, `PACKED`, `STAGED`, `SHIPPED`).
- **`shipments`**: `shipment_code (UK)`, `warehouse_id`, `carrier_id (FK -> partners.id RESTRICT)`, `dock_location_id`, `bol_number`, `tracking_number`, `trailer_number`, `status` (`READY`, `LOADING`, `SHIPPED`, `DELIVERED`, `CANCELLED`), `shipped_by`, `shipped_at`. One `Shipment` can carry many `packages` across one or more `SalesOrder`s.
- **`rma_orders` & `rma_lines`** *(New)*: Return Merchandise Authorization (`rma_code (UK)`, `customer_id`, `sales_order_id (nullable)`, `warehouse_id`, `status`: `REQUESTED`, `APPROVED`, `RECEIVED`, `INSPECTED`, `CLOSED`, `CANCELLED`). Lines track `product_id`, `expected_qty > 0`, `received_qty >= 0`, `disposition` (`RESTOCK`, `REFURBISH`, `SCRAP`, `RETURN_TO_VENDOR`).

---

### 5. Tier 4: Sample Vault & Audit Logs

- **`sample_records` & `sample_loans`**: Retained with composite FK `(warehouse_id, vault_location_id) -> locations(warehouse_id, id)`, `version` column for optimistic locking, `source_receipt_line_id (FK -> goods_receipt_lines.id SET NULL)` for provenance, and strict `CHECK` constraints (`available_qty >= 0`, `loaned_qty >= 0`, `available_qty + loaned_qty <= initial_qty`, `returned_qty + consumed_qty <= loan_qty`).
- **`audit_logs`**: Upgraded `details` from `Text` to PostgreSQL `JSONB` (`old_values`, `new_values`, `metadata`), added `actor_type` (`USER`, `SYSTEM`, `API`), `request_id`, and `ip_address`.

---

## Proposed File Changes (After Approval)

All changes are confined to backend module model files and a clean Alembic migration:

- `[MODIFY]` [auth/model.py](file:///d:/Coding/Project/wms-app/backend/app/modules/auth/model.py) — Fix `user_warehouses.warehouse_id` FK, add `updated_at`, `last_login_at`, token rotation fields.
- `[MODIFY]` [warehouses/model.py](file:///d:/Coding/Project/wms-app/backend/app/modules/warehouses/model.py) — Add `Zone`, upgrade `Location` with composite FKs, physical dimensions, sequences, and `CHECK` constraints.
- `[MODIFY]` [catalog/model.py](file:///d:/Coding/Project/wms-app/backend/app/modules/catalog/model.py) — Add `Category.parent_id`, `ProductUom`, `ProductBarcode`, physical/storage attributes.
- `[MODIFY]` [partners/model.py](file:///d:/Coding/Project/wms-app/backend/app/modules/partners/model.py) — Add `CARRIER` partner type and `PartnerAddress`.
- `[MODIFY]` [inventory/model.py](file:///d:/Coding/Project/wms-app/backend/app/modules/inventory/model.py) — Fix `StockBalance` with `NULLS NOT DISTINCT` + composite FKs + `CHECK` constraints; add `SerialNumber`, `LicensePlate`, `StockReservation`, `InventoryAllocation`, `StockTransfer`, `InventoryAdjustment`; fix `CycleCountItem`.
- `[MODIFY]` [inbound/model.py](file:///d:/Coding/Project/wms-app/backend/app/modules/inbound/model.py) — Add `ASN`, `ASNLine`, `QCInspection`; generalize `GoodsReceipt` & `PutawayTask` with composite FKs and `CHECK` constraints.
- `[MODIFY]` [outbound/model.py](file:///d:/Coding/Project/wms-app/backend/app/modules/outbound/model.py) — Add `Wave`, `WaveOrder`, `Package`, `PackageItem`, `RMAOrder`, `RMALine`; fix `PickTask` & `Shipment` cardinalities.
- `[MODIFY]` [samples/model.py](file:///d:/Coding/Project/wms-app/backend/app/modules/samples/model.py) — Add composite FK, `version`, `source_receipt_line_id`, and `CHECK` constraints.
- `[MODIFY]` [audit/model.py](file:///d:/Coding/Project/wms-app/backend/app/modules/audit/model.py) — Upgrade to `JSONB`, add `actor_type`, `request_id`, `ip_address`.

---

## Verification Plan

Once this plan is approved and implemented, we will verify the schema via:

### Automated Verification
1. **SQLAlchemy Metadata & Cycle Check**:
   - Run a Python script importing `Base.metadata` and `models_registry` to verify all mappers configure cleanly (`configure_mappers()`) and `Base.metadata.sorted_tables` succeeds with **zero circular dependency warnings/errors**.
2. **PostgreSQL DDL & Migration Validation**:
   - Generate a fresh Alembic migration (`alembic revision --autogenerate`) and apply it (`alembic upgrade head`) against a clean PostgreSQL 15+ database to verify all composite FKs, `NULLS NOT DISTINCT` unique constraints, `CHECK` constraints, and indexes compile without error.
3. **Constraint & Integrity Smoke Tests**:
   - Verify DB-level rejection of: negative `on_hand_qty`, `reserved_qty > on_hand_qty`, duplicate `stock_balances` with `lot_id IS NULL`, and cross-warehouse `location_id` references.
