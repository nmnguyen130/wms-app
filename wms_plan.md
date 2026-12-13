# WMS 2026 — Business Analysis & PostgreSQL Database Redesign

**Version 1.0** · Target: **PostgreSQL 16+** (minimum 15 for `NULLS NOT DISTINCT`)

---

## 0. Executive Summary

### Redesign Goals
1. **Three layers of work:** Business documents (*what/why*: PO, SO, receipt, shipment, return, adjustment, count) → **Work Orders** (assignable, monitorable floor work packages) → **Work Tasks** (individual stock movements).
2. **Tasks only for uniform stock moves:** `PUTAWAY`, `PICK`, `MOVE`, and `REPLENISH` work orders contain `work_tasks`. `RECEIVE`, `QC`, `PACK`, `DISPATCH`, and `COUNT` are document-driven (execution lives on `receipt_lines`, `packages`, `cycle_count_lines`), while still sharing the same `work_orders` header for assignment, priority, SLA, and monitoring.
3. **Ledger-driven balances:** `stock_balances.on_hand_qty` can change **only** via `INSERT` into `stock_ledger`; triggers apply the delta and reject any direct update.
4. **Reservations = pending tasks:** A `PENDING` (or `SKIPPED`) task sourcing a balance *is* the reservation. No separate reservation table to drift.
5. **Per-warehouse roles & exception-driven review:** `user_warehouse_roles` replaces global `users.role`. Review is required only when triggered by rules (e.g., short pick, count variance, high-value order) with `reviewed_by <> completed_by` (`CHECK`).
6. **41 tables in 3 phases:** **29** MVP (`[P1]`), **+8** Phase 2 (`[P2]`), **+4** Phase 3 (`[P3]`).

### Key Assumptions

| # | Assumption |
|---|---|
| **A1** | PostgreSQL 16+, `bigint GENERATED ALWAYS AS IDENTITY` PKs, `text + CHECK` instead of PG enums, `timestamptz` everywhere. (Swap PKs to `uuid DEFAULT uuidv7()` if offline/client IDs are needed.) |
| **A2** | All quantities stored in product base UOM as domain `qty` (`numeric(18,4)`). Packaging UOMs (`CASE`, `PALLET`) convert via `product_uoms.base_qty` in API/UI. |
| **A3** | WMS tracks quantities, not valuation or invoices. Prices on order lines are snapshots. |
| **A4** | 1 PO → many receipts (1 receipt → 1 PO); 1 SO → many shipments (1 shipment → 1 SO). Inter-warehouse transfers postponed; `MOVE` covers bin-to-bin within one warehouse. |
| **A5** | Fixed role list; role permissions live in application code. |
| **A6** | Scale: ~100 concurrent users/warehouse, a few hundred thousand ledger rows/month. Plain tables + indexes suffice; ledger partitioning is a later option. |
| **A7** | Allocation is FEFO (earliest expiry first), then lowest `pick_sequence`. |
| **A8** | Scan-verified movements (putaway, move, normal pick) need no second-person review. |
| **A9** | One barcode per packaging level (GTIN style) in `product_uoms`; `packages.code` may carry GS1 SSCC. |
| **A10** | No hard deletes of operational history. Only `DRAFT` documents may be deleted; masters are deactivated (`is_active = false`). |

### Scope by Domain

| Domain | MVP (`[P1]`) | Phase 2 (`[P2]`) | Postpone (`[P3+]`) |
|---|---|---|---|
| **Org & Access** | `warehouses`, `users`, `user_warehouse_roles`, `refresh_tokens`, `document_counters` | Self-assignment flag, RLS | Skills/certifications, shifts |
| **Master Data** | `categories`, `uoms`, `products`, `product_uoms`, `partners`, `lots`, `locations` | `replenishment_rules` | Category tree, serial numbers, multi-barcode/level, dimensions |
| **Inbound** | PO, receipts, receipt lines w/ QC, putaway | Over/short tolerance rules, ASN | Blind receipts, cross-dock, dock appointments |
| **Outbound** | SO, allocation, pick, pack, ship | Partial-release, 2nd-person pick verification | Waves, batch/zone picking, kitting |
| **Inventory** | Balances, ledger, status, adjustments, `MOVE` | Cycle counts, replenishment | Inter-warehouse transfer, valuation, partitioning |
| **Work Mgmt** | Work orders, tasks, assignment, priority, exceptions, history | Self-claim, review rules | Labor standards, SLAs, interleaving |
| **Shipping** | Shipments, packages/pallets, carrier, tracking | Delivery trips, vehicles, drivers, POD, tracking events | Carrier API integration, route optimization |
| **Returns & Exceptions** | `operation_exceptions` (all types) | Customer & supplier returns | RMA portal, refurbishment |
| **Maintenance** | — | `assets` (for vehicles) | `asset_assignments`, `maintenance_plans`, `maintenance_orders`, parts |
| **Audit & Reporting** | `audit_logs`, `stock_ledger`, work timestamps | Reporting views | Archive/partitioning, BI export |

---

## 1. Business Workflows

### 1.0 Work Model
Every floor operation follows: **Business Document → Work Order → (Work Tasks)**.
Priority is `1` (most urgent) to `10` (default `5`). Automatic creation uses a seeded service account (`users.is_service_account = true`).

| `work_type` | Source Document | Has Tasks? | Execution Record | Typical Performer |
|---|---|---|---|---|
| `RECEIVE` | `receipts` or `return_orders` | No | `receipt_lines` / `return_order_lines` | `OPERATOR` |
| `QC` | `receipts` | No | QC columns on `receipt_lines` | `QC_INSPECTOR` |
| `PUTAWAY` | `receipts` or `return_orders` | Yes (receiving → storage) | `work_tasks` | `OPERATOR` |
| `PICK` | `sales_orders` or `return_orders` | Yes (storage → staging) | `work_tasks` | `OPERATOR` |
| `PACK` | `sales_orders` | No | `packages`, `package_items` | `OPERATOR` |
| `DISPATCH` | `shipments` or `return_orders` | No | Shipment status + ledger | `OPERATOR` |
| `MOVE` | None (ad hoc transfer) | Yes | `work_tasks` | `OPERATOR` |
| `REPLENISH` | None (replenishment rule) | Yes | `work_tasks` | `OPERATOR` |
| `COUNT` | `cycle_counts` | No | `cycle_count_lines` | `OPERATOR` / `INVENTORY_CONTROLLER` |

- Operators who start a document operation themselves (open a receipt, start packing) create the work order already `IN_PROGRESS` and assigned to themselves.
- `warehouses.allows_self_assignment` controls only whether operators may claim queued `OPEN` work.

### 1.1 Inbound
1. **PO:** `PROCUREMENT` creates PO (`DRAFT`) with lines, then issues it (`ISSUED`).
2. **Arrival:** `SUPERVISOR` or `OPERATOR` opens a `receipt` (`OPEN`) against the PO at a `RECEIVING` location → creates `RECEIVE` work order (`due_at` = PO `expected_date`).
3. **Count & Scan:** Operator scans `product_uoms.barcode`, enters lot/expiry if required (creates lot if new), counts → upserts `receipt_lines` (`received_by`), posts `RECEIPT` ledger row into receiving balance (`QC_HOLD` if `products.requires_qc`, else `AVAILABLE`), increments `purchase_order_lines.received_qty` within `over_receipt_pct`.
4. **Discrepancies:** Short → close receipt, raise `SHORT_RECEIPT`. Over beyond tolerance → block excess, raise `OVER_RECEIPT`. Damaged → receive then reject in QC or raise `DAMAGED_GOODS`. Wrong item → do not post, raise `WRONG_ITEM`.
5. **Close Receipt:** Operator closes receipt (`CLOSED`, `closed_at`) and completes `RECEIVE` work order (`requires_review = true` if any exception exists).
6. **QC:** First line with `qc_status = 'PENDING'` creates one `QC` work order per receipt. Inspector records accepted/rejected qty → ledger `QC_ACCEPT` (`QC_HOLD` → `AVAILABLE`) and `QC_REJECT` (`QC_HOLD` → `QUARANTINE`).
7. **Putaway:** `AVAILABLE` qty in receiving not yet covered by tasks triggers one `PUTAWAY` work order per receipt with tasks (`receiving` → suggested storage bin). Operator scans destination (may override) → ledger `PUTAWAY`.
8. **Completion:** PO becomes `PARTIALLY_RECEIVED` or `COMPLETED` (can be closed short by `PROCUREMENT`/`SUPERVISOR`/`WAREHOUSE_MANAGER`).

### 1.2 Outbound
1. **Order:** `SALES` creates SO (`DRAFT`) with ship-to snapshot & priority, then confirms (`CONFIRMED`).
2. **Allocation:** On confirm (or manual run), system allocates per line from `AVAILABLE`, non-expired, `is_pickable` balances (excluding open cycle-count locks), ordered by `expiry_date`, `pick_sequence`. Creates `PICK` tasks + increments `reserved_qty` on balance and SO line. Unallocated qty remains backorder (retried by periodic job). Result: one `PICK` work order (`OPEN`), SO status `ALLOCATED`.
3. **Planning & Picking:** Supervisor assigns (or operator claims). Operator follows `pick_sequence`, scans location + item, confirms qty → releases reservation, posts ledger `PICK` (source → `STAGING`).
   - Short pick: task `COMPLETED` with `actual_qty < expected_qty`, raises `SHORT_PICK`, shortfall returns to allocation.
   - Empty bin: task `SKIPPED` with reason, raises `LOCATION_EMPTY` (reservation **kept** until planner retries/cancels or recount adjusts).
4. **Pick Verification:** Orders with `requires_review` (short/skipped tasks, high value) go to `PENDING_REVIEW` (different user verifies). SO becomes `PICKED` when all lines are picked or manager releases partial.
5. **Packing:** `PACK` work order created. Packer creates `shipment` (`PACKING`), creates `packages` (cartons/pallets), scans `package_items` (capped at `picked_qty`). Closing packing sets shipment `PACKED`.
6. **Carrier/Trip & Dispatch:** Supervisor assigns **either** `carrier_id` (+ `tracking_number`) **or** `delivery_trip_id` (never both). `DISPATCH` work order created; operator scans packages out → ledger `SHIPMENT` from `STAGING`, increments `shipped_qty`, sets shipment `SHIPPED` and SO `PARTIALLY_SHIPPED` / `SHIPPED`.
7. **Cancellation:** Before picking → cancel tasks (release reservations), increase `cancelled_qty`. After picking → create `MOVE` work order to return staged stock to storage.

### 1.3 Inventory Control
- **Status Model:** `AVAILABLE`, `QC_HOLD`, `QUARANTINE`, `DAMAGED` are part of the balance key. Changing status is a paired ledger move (out of old balance, into new balance).
- **Transfers (`MOVE`):** Created by `INVENTORY_CONTROLLER`, `SUPERVISOR`, or `WAREHOUSE_MANAGER`. Tasks reserve source and execute like any task.
- **Replenishment (`[P2]`):** `replenishment_rules` define `min_qty` / `target_qty` per pick face. If `on_hand - reserved + open_replenish < min_qty`, creates `REPLENISH` work order from reserve storage (FEFO).
- **Adjustments:** Any warehouse role drafts with `reason_code`; submits; if `approval_required`, a manager other than creator approves; posting writes `ADJUSTMENT` ledger rows.
- **Cycle Counts (`[P2]`):** `INVENTORY_CONTROLLER` plans count; lines snapshot `system_qty`; `COUNT` work order assigned (blind by default); counters record `counted_qty`. Variances reviewed by someone other than counter (`RECOUNT` or `ACCEPTED` → posts `ADJUSTMENT` with reason `COUNT_VARIANCE`). Balances with open count lines are locked from allocation and new tasks.
- **Reconciliation:** Nightly job verifies: (a) `on_hand_qty = sum(ledger)`, (b) `reserved_qty = sum(open tasks)`, (c) moves net to 0, (d) SO/PO line counters match tasks/packages/receipts.

### 1.4 Work Management
- **Assignment & Claiming:** Planners set `priority`, `due_at`, `assigned_to`. Self-claim uses `FOR UPDATE SKIP LOCKED`.
- **Reassignment:** Allowed in `OPEN`, `ASSIGNED`, `IN_PROGRESS`. Completed tasks keep `executed_by`; remaining tasks move to new assignee; `audit_logs` records from/to and reason.
- **Cancellation:** Manager/supervisor with mandatory reason. If no tasks executed → `CANCELLED`, reservations released. If some executed → close short (cancel pending tasks, complete/review order with executed work).
- **Late Work:** `due_at < now()` on unfinished orders (no status/timer needed).

### 1.5 Shipping & Delivery (`[P2]` for trips, POD, events)
- **Packages:** `CARTON`, `PALLET`, `CRATE`, `OTHER`; cartons can nest on pallets (`parent_package_id`).
- **Own Fleet:** `delivery_trips` (`vehicle_asset_id` + `driver_user_id`) with `stop_sequence`. Driver records `DELIVERED` (`delivered_to_name`, `pod_ref`) or `FAILED` (`failure_reason`).
- **Failed Delivery:** Re-dispatch (`FAILED → SHIPPED` on new trip/carrier) or `RETURNED` (creates customer return order with reason `DELIVERY_FAILED`).

### 1.6 Returns (`[P2]`) & Exceptions (`[P1]`)
- **Customer Return (`[P2]`):** `SALES` requests → `WAREHOUSE_MANAGER` approves (`<> requester`) → `RECEIVE` work order posts `CUSTOMER_RETURN` into `RETURNS` location (`QC_HOLD`) → line disposition: `RESTOCK` (`QC_ACCEPT` + `PUTAWAY`), `QUARANTINE` (`QC_REJECT`), or `SCRAP` (`ADJUSTMENT` `DAMAGE`).
- **Supplier Return (`[P2]`):** `QC_INSPECTOR` / `PROCUREMENT` requests → `WAREHOUSE_MANAGER` approves → `PICK` to staging → `DISPATCH` posts `SUPPLIER_RETURN`.
- **Exceptions (`[P1]`):** `operation_exceptions` tracks deviations; manager/supervisor resolves with `resolution_type`, note, and optional linked adjustment/work order.

| Exception Type | Raised By | Typical Resolution |
|---|---|---|
| `SHORT_RECEIPT` / `OVER_RECEIPT` / `WRONG_ITEM` | Operator | Close PO short, amend PO, or supplier return |
| `DAMAGED_GOODS` / `QC_FAILED` | Operator, QC | Quarantine → supplier return or scrap adjustment |
| `SHORT_PICK` | System (under-qty) | Reallocate, backorder, or reduce line |
| `LOCATION_EMPTY` | Operator (`SKIPPED`) | `COUNT` work order, adjustment, reallocate |
| `COUNT_VARIANCE` | System | Recount or accept → adjustment |
| `MISSING_INVENTORY` | Operator, INV | Investigation → adjustment (`LOSS`) |
| `DELIVERY_FAILED` | Driver, System | Re-dispatch or customer return |
| `OTHER` | Anyone | Manager note |

### 1.7 Warehouse Maintenance (`[P3]`; `assets` in `[P2]`)
- **Assets:** `FORKLIFT`, `PALLET_JACK`, `SCANNER`, `PRINTER`, `CONVEYOR`, `RACKING`, `VEHICLE`, `OTHER`. Status: `AVAILABLE`, `IN_MAINTENANCE`, `OUT_OF_SERVICE`, `RETIRED`.
- **Assignments:** `asset_assignments` tracks active holder (partial unique index `WHERE released_at IS NULL`).
- **Preventive:** `maintenance_plans` (`interval_days`, `lead_days`) auto-create `PREVENTIVE` orders in `APPROVED` via service account.
- **Corrective:** Any user requests (`REQUESTED`) → `WAREHOUSE_MANAGER` approves/rejects → `SUPERVISOR` assigns technician/vendor → `IN_MAINTENANCE` (tracks `downtime_started_at` / `downtime_ended_at`) → technician completes → different user verifies & closes.
- **Parts:** `maintenance_order_parts` with `product_id` posts `ADJUSTMENT` (`MAINTENANCE_USE`).

---

## 2. Role & Responsibility Matrix

### 2.1 Roles (per warehouse in `user_warehouse_roles`)
Global `users.is_system_admin` covers users, warehouses, and master data (no operational authority by itself). One person may hold multiple roles in the same warehouse.

| Role | Code | Purpose |
|---|---|---|
| `WAREHOUSE_MANAGER` | `WM` | Owns operations; plans/monitors all work, approves adjustments/returns/maintenance, resolves exceptions |
| `SUPERVISOR` | `SUP` | Shift lead; plans/assigns work, reviews completed work, assigns carriers/trips, runs dispatch |
| `OPERATOR` | `OP` | Executes receiving, putaway, picking, packing, dispatch, moves, counts; reports exceptions |
| `QC_INSPECTOR` | `QC` | Records QC inspection results; initiates supplier returns |
| `INVENTORY_CONTROLLER` | `INV` | Plans cycle counts, drafts adjustments, creates `MOVE` orders, maintains replenishment rules |
| `PROCUREMENT` | `PRO` | Purchase orders; requests supplier returns |
| `SALES` | `SAL` | Sales orders; requests customer returns |
| `DRIVER` | `DRV` | Executes own delivery trips; records delivery & POD |
| `MAINTENANCE_TECH` | `TECH` | Executes maintenance orders |
| `VIEWER` | `VIEW` | Read-only |

### 2.2 Responsibility Matrix

| Operation | Creates / Requests | Plans & Assigns | Responsible / Performs | Verifies / Approves | Monitors |
|---|---|---|---|---|---|
| **Purchase Order** | `PRO` | — | `PRO` | — | `WM`, `PRO` |
| **Receiving** | `OP` / `SUP` / System | `SUP`, `WM` | `OP` | `SUP` (only if exceptions) | `WM`, `SUP` |
| **QC Inspection** | System | `SUP`, `WM` | `QC` | — (`WM` reviews failed lots) | `WM` |
| **Putaway** | System | `SUP`, `WM` | `OP` | — (scan-verified) | `WM` |
| **Sales Order** | `SAL` | — | `SAL` | — | `SAL`, `WM` |
| **Allocation** | System / `WM` | `WM` | System | — | `WM` |
| **Picking** | System | `SUP`, `WM` | `OP` | `SUP`/`WM` if `requires_review` (never picker) | `WM`, `SUP` |
| **Packing** | System | `SUP`, `WM` | `OP` | — (scan vs picked; optional `SUP`) | `WM`, `SUP` |
| **Carrier / Trip** | `SUP` | `SUP` | `SUP` | — | `WM` |
| **Dispatch** | System | `SUP` | `OP` | — (package scan) | `WM`, `SUP` |
| **Delivery Trip** | `SUP` | `SUP` | `DRV` | — | `WM`, `SUP` |
| **Transfer (`MOVE`)** | `INV`, `SUP`, `WM` | `SUP`, `WM` | `OP` | — | `WM` |
| **Replenishment** | System (rule) | `SUP` | `OP` | — | `WM` |
| **Adjustment** | Any (typically `INV`) | — | System posts | `WM` (`<> creator`) if `approval_required` | `WM` |
| **Cycle Count** | `INV` | `SUP`, `WM` | `OP` | `SUP`/`WM` (`<> counter`) | `WM` |
| **Customer Return** | `SAL` | `WM` approves; `SUP` assigns | `OP` (receive), `QC` (inspect) | `WM` (`<> requester`) | `WM` |
| **Supplier Return** | `QC`, `PRO` | `WM` approves; `SUP` assigns | `OP` (pick/dispatch) | `WM` (`<> requester`) | `WM` |
| **Exception** | `OP`, `QC`, System | — | `WM` or `SUP` | Resolver records resolution | `WM` |
| **Maintenance (Corrective)** | Any user | `WM` approves; `SUP` assigns | `TECH` | Verifier (`<> TECH`) | `WM`, `SUP` |
| **Maintenance (Preventive)** | System (plan) | `SUP` | `TECH` | Verifier (`<> TECH`) | `WM` |

### 2.3 Segregation-of-Duties (SoD) Rules
- **SD1:** Work order `reviewed_by <> completed_by` (`CHECK`) and `<> every task.executed_by` (service).
- **SD2:** Adjustment `approved_by <> created_by` when `approval_required` (`CHECK`).
- **SD3:** Return order `approved_by <> created_by` (`CHECK`).
- **SD4:** Maintenance order `verified_by <> completed_by` (`CHECK`).
- **SD5:** Count variances accepted by someone other than the counter (via SD1 on `COUNT` work order).
- **SD6:** Planner may assign work to self only if they also hold `OPERATOR` (service).

---

## 3. Database Schema (41 Tables)

### 3.1 Conventions
- **PK:** `id bigint GENERATED ALWAYS AS IDENTITY` unless noted.
- **Timestamps:** Every table has `created_at timestamptz NOT NULL DEFAULT now()`. Tables marked `+upd` also have `updated_at timestamptz NOT NULL DEFAULT now()` maintained by trigger `set_updated_at`.
- **Phase tags:** `[P1]` MVP (29 tables), `[P2]` Phase 2 (+8), `[P3]` Phase 3 (+4).
- **Notation:**
  - `col → table (w)` = composite FK `(warehouse_id, col) → table (warehouse_id, id)` (every warehouse-scoped table has implicit `UNIQUE (warehouse_id, id)`).
  - `(lot)` = composite FK `(product_id, lot_id) → lots (product_id, id)` (skipped if `lot_id IS NULL`).
  - `ON DELETE RESTRICT` unless stated; Line → Header FKs are `CASCADE` (blocked by `forbid_delete_unless_draft` on non-`DRAFT` headers).
  - Abbreviations: `CK` (CHECK), `UQ` (UNIQUE), `IX` (INDEX), `PK` (PRIMARY KEY).

```sql
CREATE DOMAIN qty AS numeric(18,4)
  CHECK (VALUE <> 'NaN'::numeric AND abs(VALUE) < 1e13);
```

### 3.2 Organization & Access

```sql
warehouses +upd [P1]
  code                    text NOT NULL                      UQ
  name                    text NOT NULL
  address                 text
  timezone                text NOT NULL DEFAULT 'UTC'
  allows_self_assignment  boolean NOT NULL DEFAULT false     -- operators may claim OPEN work
  is_active               boolean NOT NULL DEFAULT true

users +upd [P1]
  email                   text NOT NULL                      UQ on lower(email)
  password_hash           text                               -- NULL only for service accounts
  full_name               text NOT NULL
  employee_code           text                               UQ
  phone                   text
  is_system_admin         boolean NOT NULL DEFAULT false
  is_service_account      boolean NOT NULL DEFAULT false     -- seeded actor; cannot log in
  token_version           integer NOT NULL DEFAULT 1         CK >= 1
  failed_login_attempts   integer NOT NULL DEFAULT 0         CK >= 0
  locked_until            timestamptz
  last_login_at           timestamptz
  is_active               boolean NOT NULL DEFAULT true
  CK (is_service_account OR password_hash IS NOT NULL)

user_warehouse_roles [P1]                                    -- no id
  user_id                 bigint NOT NULL → users
  warehouse_id            bigint NOT NULL → warehouses
  role                    text NOT NULL  CK IN ('WAREHOUSE_MANAGER','SUPERVISOR','OPERATOR',
                            'QC_INSPECTOR','INVENTORY_CONTROLLER','PROCUREMENT','SALES',
                            'DRIVER','MAINTENANCE_TECH','VIEWER')
  PK (user_id, warehouse_id, role)
  IX (warehouse_id, role)

refresh_tokens [P1]                                          -- no id
  jti                     uuid PK
  user_id                 bigint NOT NULL → users ON DELETE CASCADE
  expires_at              timestamptz NOT NULL
  revoked_at              timestamptz
  CK (expires_at > created_at)
  IX (user_id) WHERE revoked_at IS NULL

document_counters [P1]                                       -- no id, no created_at
  warehouse_id            bigint → warehouses
  doc_type                text                               -- PO, SO, RCV, WO, SHP, ADJ, CNT, RET, TRP, MNT
  period_year             smallint
  last_number             integer NOT NULL DEFAULT 0
  PK (warehouse_id, doc_type, period_year)
  -- next code: INSERT .. ON CONFLICT DO UPDATE SET last_number = last_number + 1 RETURNING last_number
```

### 3.3 Master Data

```sql
categories +upd [P1]
  code                    text NOT NULL                      UQ
  name                    text NOT NULL
  description             text
  is_active               boolean NOT NULL DEFAULT true

uoms [P1]                                                    -- no id
  code                    text PK                            -- PCS, KG, CASE, PALLET
  name                    text NOT NULL
  decimals                smallint NOT NULL DEFAULT 0        CK BETWEEN 0 AND 4

products +upd [P1]
  category_id             bigint → categories
  sku                     text NOT NULL                      UQ, CK length(trim(sku)) > 0
  name                    text NOT NULL
  description             text
  base_uom                text NOT NULL → uoms
  unit_price              numeric(18,4) NOT NULL DEFAULT 0   CK >= 0
  cost_price              numeric(18,4) NOT NULL DEFAULT 0   CK >= 0
  requires_lot            boolean NOT NULL DEFAULT false
  requires_expiry         boolean NOT NULL DEFAULT false     CK (NOT requires_expiry OR requires_lot)
  requires_qc             boolean NOT NULL DEFAULT false
  is_active               boolean NOT NULL DEFAULT true
  IX (category_id)

product_uoms [P1]                                            -- packaging levels + barcodes; no id
  product_id              bigint → products
  uom_code                text → uoms
  base_qty                qty NOT NULL                       CK > 0
  barcode                 text                               UQ (global), CK length(trim(barcode)) > 0
  weight_kg               numeric(10,3)                      CK >= 0
  PK (product_id, uom_code)
  -- deferred trigger: exactly one row has uom_code = products.base_uom and base_qty = 1

partners +upd [P1]
  code                    text NOT NULL                      UQ
  name                    text NOT NULL
  is_supplier             boolean NOT NULL DEFAULT false
  is_customer             boolean NOT NULL DEFAULT false
  is_carrier              boolean NOT NULL DEFAULT false
  email                   text
  phone                   text
  address                 text
  tax_id                  text
  contact_name            text
  is_active               boolean NOT NULL DEFAULT true
  CK (is_supplier OR is_customer OR is_carrier)

lots [P1]
  product_id              bigint NOT NULL → products
  lot_number              text NOT NULL
  supplier_id             bigint → partners
  manufactured_date       date
  expiry_date             date
  UQ (product_id, lot_number), UQ (product_id, id)
  CK (expiry_date IS NULL OR manufactured_date IS NULL OR expiry_date >= manufactured_date)
  IX (product_id, expiry_date)

locations +upd [P1]
  warehouse_id            bigint NOT NULL → warehouses
  parent_id               bigint → locations (w)             -- zone > aisle > rack > bin
  code                    text NOT NULL
  name                    text
  barcode                 text
  location_type           text NOT NULL  CK IN ('RECEIVING','STORAGE','PICKING','STAGING',
                            'PACKING','QC_HOLD','QUARANTINE','RETURNS')
  can_store_inventory     boolean NOT NULL DEFAULT true      -- false for zone/aisle grouping
  is_pickable             boolean NOT NULL DEFAULT false
  pick_sequence           integer                            CK >= 0
  max_capacity            qty                                CK > 0 (informational)
  is_active               boolean NOT NULL DEFAULT true
  UQ (warehouse_id, code), UQ (warehouse_id, barcode)
  CK (parent_id IS NULL OR parent_id <> id)
  CK (NOT is_pickable OR can_store_inventory)
  CK (NOT is_pickable OR location_type IN ('STORAGE','PICKING'))
  IX (warehouse_id, location_type) WHERE is_active
  IX (warehouse_id, pick_sequence) WHERE is_pickable
  IX (parent_id)

replenishment_rules +upd [P2]
  warehouse_id            bigint NOT NULL → warehouses
  location_id             bigint NOT NULL → locations (w)    -- pick face
  product_id              bigint NOT NULL → products
  min_qty                 qty NOT NULL                       CK >= 0
  target_qty              qty NOT NULL                       CK > min_qty
  is_active               boolean NOT NULL DEFAULT true
  UQ (location_id, product_id)
```

### 3.4 Inbound

```sql
purchase_orders +upd [P1]
  warehouse_id            bigint NOT NULL → warehouses
  supplier_id             bigint NOT NULL → partners         -- app checks is_supplier
  code                    text NOT NULL
  status                  text NOT NULL DEFAULT 'DRAFT'  CK IN ('DRAFT','ISSUED',
                            'PARTIALLY_RECEIVED','COMPLETED','CANCELLED')
  expected_date           date
  note                    text
  created_by              bigint NOT NULL → users
  issued_by               bigint → users
  issued_at               timestamptz
  UQ (warehouse_id, code)
  CK (status = 'DRAFT' OR (issued_by IS NOT NULL AND issued_at IS NOT NULL) OR status = 'CANCELLED')
  IX (warehouse_id, status), IX (supplier_id)

purchase_order_lines [P1]
  warehouse_id            bigint NOT NULL
  purchase_order_id       bigint NOT NULL → purchase_orders (w) ON DELETE CASCADE
  line_no                 integer NOT NULL                   CK >= 1
  product_id              bigint NOT NULL → products
  ordered_qty             qty NOT NULL                       CK > 0
  received_qty            qty NOT NULL DEFAULT 0             CK >= 0
  over_receipt_pct        numeric(5,2) NOT NULL DEFAULT 0    CK BETWEEN 0 AND 100
  unit_price              numeric(18,4) NOT NULL DEFAULT 0   CK >= 0
  UQ (purchase_order_id, line_no), UQ (warehouse_id, product_id, id)
  CK (received_qty <= ordered_qty * (1 + over_receipt_pct / 100))

receipts +upd [P1]
  warehouse_id            bigint NOT NULL
  purchase_order_id       bigint NOT NULL → purchase_orders (w)
  receiving_location_id   bigint NOT NULL → locations (w)    -- type RECEIVING (service check)
  code                    text NOT NULL
  status                  text NOT NULL DEFAULT 'OPEN'  CK IN ('OPEN','CLOSED','CANCELLED')
  note                    text
  created_by              bigint NOT NULL → users
  closed_at               timestamptz
  UQ (warehouse_id, code)
  CK ((status = 'CLOSED') = (closed_at IS NOT NULL) OR status = 'CANCELLED')
  IX (warehouse_id, status), IX (purchase_order_id)

receipt_lines [P1]
  warehouse_id            bigint NOT NULL
  receipt_id              bigint NOT NULL → receipts (w) ON DELETE CASCADE
  po_line_id              bigint NOT NULL
  product_id              bigint NOT NULL
  lot_id                  bigint                             (lot); trigger checks requires_lot
  received_qty            qty NOT NULL                       CK > 0
  accepted_qty            qty NOT NULL DEFAULT 0             CK >= 0
  rejected_qty            qty NOT NULL DEFAULT 0             CK >= 0
  qc_status               text NOT NULL  CK IN ('NOT_REQUIRED','PENDING','PASSED','PARTIAL','FAILED')
  reject_reason           text
  qc_note                 text
  received_by             bigint NOT NULL → users
  inspected_by            bigint → users
  inspected_at            timestamptz
  FK (warehouse_id, product_id, po_line_id) → purchase_order_lines
  UQ (receipt_id, po_line_id, lot_id) NULLS NOT DISTINCT
  UQ (warehouse_id, product_id, id)
  CK (accepted_qty + rejected_qty <= received_qty)
  CK (qc_status <> 'NOT_REQUIRED' OR accepted_qty = received_qty)
  CK (qc_status <> 'PENDING' OR (accepted_qty = 0 AND rejected_qty = 0))
  CK (qc_status NOT IN ('PASSED','PARTIAL','FAILED') OR
      (accepted_qty + rejected_qty = received_qty AND inspected_by IS NOT NULL AND inspected_at IS NOT NULL))
  CK (rejected_qty = 0 OR reject_reason IS NOT NULL)
  IX (po_line_id), IX (lot_id), IX (warehouse_id, receipt_id)
  IX (receipt_id) WHERE qc_status = 'PENDING'
```

### 3.5 Outbound & Delivery

```sql
sales_orders +upd [P1]
  warehouse_id            bigint NOT NULL
  customer_id             bigint NOT NULL → partners         -- app checks is_customer
  code                    text NOT NULL
  status                  text NOT NULL DEFAULT 'DRAFT'  CK IN ('DRAFT','CONFIRMED','ALLOCATED',
                            'PICKING','PICKED','PARTIALLY_SHIPPED','SHIPPED','DELIVERED','CANCELLED')
  priority                smallint NOT NULL DEFAULT 5        CK BETWEEN 1 AND 10
  requested_ship_date     date
  ship_to_name            text
  ship_to_address         text
  ship_to_phone           text
  carrier_id              bigint → partners                  -- preferred carrier (is_carrier)
  note                    text
  created_by              bigint NOT NULL → users
  confirmed_at            timestamptz
  UQ (warehouse_id, code)
  CK (status = 'DRAFT' OR status = 'CANCELLED' OR ship_to_address IS NOT NULL)
  IX (warehouse_id, status, requested_ship_date), IX (customer_id)

sales_order_lines [P1]
  warehouse_id            bigint NOT NULL
  sales_order_id          bigint NOT NULL → sales_orders (w) ON DELETE CASCADE
  line_no                 integer NOT NULL                   CK >= 1
  product_id              bigint NOT NULL → products
  ordered_qty             qty NOT NULL                       CK > 0
  reserved_qty            qty NOT NULL DEFAULT 0
  picked_qty              qty NOT NULL DEFAULT 0             -- cumulative, includes shipped
  shipped_qty             qty NOT NULL DEFAULT 0
  cancelled_qty           qty NOT NULL DEFAULT 0
  unit_price              numeric(18,4) NOT NULL DEFAULT 0   CK >= 0
  UQ (sales_order_id, line_no), UQ (warehouse_id, product_id, id)
  CK (reserved_qty >= 0 AND picked_qty >= 0 AND shipped_qty >= 0 AND cancelled_qty >= 0)
  CK (shipped_qty <= picked_qty)
  CK (reserved_qty + picked_qty + cancelled_qty <= ordered_qty)

shipments +upd [P1]
  warehouse_id            bigint NOT NULL
  sales_order_id          bigint NOT NULL → sales_orders (w)
  code                    text NOT NULL
  status                  text NOT NULL DEFAULT 'PACKING'  CK IN ('PACKING','PACKED','SHIPPED',
                            'DELIVERED','FAILED','RETURNED','CANCELLED')
  staging_location_id     bigint NOT NULL → locations (w)
  carrier_id              bigint → partners
  delivery_trip_id        bigint → delivery_trips (w)        -- [P2] ALTER TABLE
  stop_sequence           smallint                           -- [P2] ALTER TABLE
  tracking_number         text
  created_by              bigint NOT NULL → users
  shipped_by              bigint → users
  shipped_at              timestamptz
  delivered_at            timestamptz
  delivered_to_name       text
  pod_ref                 text
  failure_reason          text
  note                    text
  UQ (warehouse_id, code)
  UQ (carrier_id, tracking_number) WHERE tracking_number IS NOT NULL
  CK (carrier_id IS NULL OR delivery_trip_id IS NULL)        -- carrier XOR own fleet
  CK (status NOT IN ('SHIPPED','DELIVERED','FAILED','RETURNED')
      OR (num_nonnulls(carrier_id, delivery_trip_id) = 1 AND shipped_by IS NOT NULL AND shipped_at IS NOT NULL))
  CK (status <> 'DELIVERED' OR delivered_at IS NOT NULL)
  CK (status <> 'FAILED' OR failure_reason IS NOT NULL)
  IX (sales_order_id), IX (warehouse_id, status), IX (delivery_trip_id, stop_sequence)

packages [P1]
  warehouse_id            bigint NOT NULL
  shipment_id             bigint NOT NULL → shipments (w)
  code                    text NOT NULL                      UQ (global; SSCC if GS1)
  package_type            text NOT NULL  CK IN ('CARTON','PALLET','CRATE','OTHER')
  parent_package_id       bigint                             -- carton on a pallet
  gross_weight_kg         numeric(10,3)                      CK >= 0
  created_by              bigint NOT NULL → users
  UQ (shipment_id, id)
  FK (shipment_id, parent_package_id) → packages (shipment_id, id)
  CK (parent_package_id IS NULL OR (parent_package_id <> id AND package_type <> 'PALLET'))
  IX (shipment_id)

package_items [P1]
  warehouse_id            bigint NOT NULL
  package_id              bigint NOT NULL → packages (w)
  sales_order_line_id     bigint NOT NULL
  product_id              bigint NOT NULL
  lot_id                  bigint                             (lot)
  qty                     qty NOT NULL                       CK > 0
  packed_by               bigint NOT NULL → users
  FK (warehouse_id, product_id, sales_order_line_id) → sales_order_lines
  UQ (package_id, sales_order_line_id, lot_id) NULLS NOT DISTINCT
  IX (sales_order_line_id), IX (lot_id)
  -- trigger package_items_same_order: line's sales_order_id = shipment's sales_order_id

delivery_trips +upd [P2]
  warehouse_id            bigint NOT NULL
  code                    text NOT NULL
  status                  text NOT NULL DEFAULT 'PLANNED'  CK IN ('PLANNED','LOADING','IN_TRANSIT',
                            'COMPLETED','CANCELLED')
  vehicle_asset_id        bigint NOT NULL → assets (w)       -- asset_type = VEHICLE
  driver_user_id          bigint NOT NULL → users            -- holds DRIVER role
  planned_date            date NOT NULL
  departed_at             timestamptz
  completed_at            timestamptz
  created_by              bigint NOT NULL → users
  note                    text
  UQ (warehouse_id, code)
  CK (completed_at IS NULL OR departed_at IS NULL OR completed_at >= departed_at)
  IX (driver_user_id, status), IX (warehouse_id, planned_date)

shipment_events [P2]  append-only
  warehouse_id            bigint NOT NULL
  shipment_id             bigint NOT NULL → shipments (w)
  event_type              text NOT NULL  CK IN ('PICKED_UP','IN_TRANSIT','OUT_FOR_DELIVERY',
                            'DELIVERED','DELIVERY_ATTEMPT_FAILED','EXCEPTION','OTHER')
  location_text           text
  description             text
  occurred_at             timestamptz NOT NULL
  source                  text NOT NULL  CK IN ('MANUAL','CARRIER_API')
  recorded_by             bigint → users
  IX (shipment_id, occurred_at)
```

### 3.6 Inventory

```sql
stock_balances +upd [P1]                                     -- never deleted
  warehouse_id            bigint NOT NULL
  location_id             bigint NOT NULL → locations (w)
  product_id              bigint NOT NULL → products
  lot_id                  bigint                             (lot)
  status                  text NOT NULL DEFAULT 'AVAILABLE'  CK IN ('AVAILABLE','QC_HOLD','QUARANTINE','DAMAGED')
  on_hand_qty             qty NOT NULL DEFAULT 0             -- changed ONLY by stock_ledger trigger
  reserved_qty            qty NOT NULL DEFAULT 0             -- = sum(expected_qty) of PENDING/SKIPPED tasks
  version                 integer NOT NULL DEFAULT 1         CK >= 1
  UQ uq_stock_balance (warehouse_id, location_id, product_id, lot_id, status) NULLS NOT DISTINCT
  CK (on_hand_qty >= 0 AND reserved_qty >= 0 AND reserved_qty <= on_hand_qty)
  IX (warehouse_id, product_id, lot_id) WHERE status = 'AVAILABLE' AND on_hand_qty > reserved_qty
  IX (location_id), IX (product_id, lot_id)

stock_ledger [P1]  append-only
  txn_id                  uuid NOT NULL                      -- shared by all rows of one atomic move
  warehouse_id            bigint NOT NULL                    -- copied from balance by BEFORE INSERT trigger
  balance_id              bigint NOT NULL
  location_id             bigint NOT NULL                    -- copied from balance
  product_id              bigint NOT NULL                    -- copied from balance
  lot_id                  bigint                             -- copied from balance
  stock_status            text NOT NULL                      -- copied from balance
  qty_change              qty NOT NULL                       CK <> 0
  balance_after           qty NOT NULL                       CK >= 0 (set by trigger)
  movement_type           text NOT NULL  CK IN ('RECEIPT','CUSTOMER_RETURN','QC_ACCEPT','QC_REJECT',
                            'PUTAWAY','PICK','MOVE','REPLENISH','SHIPMENT','SUPPLIER_RETURN','ADJUSTMENT')
  source_type             text NOT NULL  CK IN ('RECEIPT_LINE','WORK_TASK','SHIPMENT','ADJUSTMENT','RETURN_LINE')
  source_id               bigint NOT NULL
  source_code             text
  reason_code             text
  performed_by            bigint NOT NULL → users
  note                    text
  FK (warehouse_id, balance_id) → stock_balances (warehouse_id, id)
  FK (warehouse_id, location_id) → locations (w); (lot); product_id → products
  CK ((movement_type, source_type) IN (
      ('RECEIPT','RECEIPT_LINE'), ('QC_ACCEPT','RECEIPT_LINE'), ('QC_ACCEPT','RETURN_LINE'),
      ('QC_REJECT','RECEIPT_LINE'), ('QC_REJECT','RETURN_LINE'),
      ('CUSTOMER_RETURN','RETURN_LINE'), ('SUPPLIER_RETURN','RETURN_LINE'),
      ('PUTAWAY','WORK_TASK'), ('PICK','WORK_TASK'), ('MOVE','WORK_TASK'), ('REPLENISH','WORK_TASK'),
      ('SHIPMENT','SHIPMENT'), ('ADJUSTMENT','ADJUSTMENT')))
  IX (balance_id, id), IX (product_id, lot_id, created_at), IX (warehouse_id, created_at)
  IX (source_type, source_id), IX (txn_id), IX (performed_by, created_at)

inventory_adjustments +upd [P1]
  warehouse_id            bigint NOT NULL
  code                    text NOT NULL
  status                  text NOT NULL DEFAULT 'DRAFT'  CK IN ('DRAFT','PENDING_APPROVAL','POSTED','REJECTED','CANCELLED')
  reason_code             text NOT NULL  CK IN ('DAMAGE','LOSS','FOUND','EXPIRED','COUNT_VARIANCE',
                            'DATA_CORRECTION','MAINTENANCE_USE','STATUS_CHANGE','OTHER')
  cycle_count_id          bigint → cycle_counts (w)          -- [P2] ALTER TABLE
  approval_required       boolean NOT NULL DEFAULT true
  note                    text
  created_by              bigint NOT NULL → users
  submitted_at            timestamptz
  approved_by             bigint → users
  approved_at             timestamptz
  posted_at               timestamptz
  rejection_reason        text
  UQ (warehouse_id, code)
  CK (approved_by IS NULL OR approved_by <> created_by)      -- SD2
  CK (status <> 'POSTED' OR (posted_at IS NOT NULL AND (NOT approval_required OR approved_by IS NOT NULL)))
  CK (status <> 'REJECTED' OR rejection_reason IS NOT NULL)
  IX (warehouse_id, status)

inventory_adjustment_lines [P1]
  warehouse_id            bigint NOT NULL
  adjustment_id           bigint NOT NULL → inventory_adjustments (w) ON DELETE CASCADE
  line_no                 integer NOT NULL                   CK >= 1
  location_id             bigint NOT NULL → locations (w)
  product_id              bigint NOT NULL → products
  lot_id                  bigint                             (lot)
  stock_status            text NOT NULL DEFAULT 'AVAILABLE'  CK IN ('AVAILABLE','QC_HOLD','QUARANTINE','DAMAGED')
  qty_delta               qty NOT NULL                       CK <> 0
  note                    text
  UQ (adjustment_id, line_no)

cycle_counts +upd [P2]
  warehouse_id            bigint NOT NULL
  code                    text NOT NULL
  count_type              text NOT NULL  CK IN ('CYCLE','FULL','SPOT')
  status                  text NOT NULL DEFAULT 'PLANNED'  CK IN ('PLANNED','COUNTING','RECONCILING','COMPLETED','CANCELLED')
  planned_date            date
  blind_count             boolean NOT NULL DEFAULT true
  note                    text
  created_by              bigint NOT NULL → users
  completed_at            timestamptz
  UQ (warehouse_id, code)

cycle_count_lines [P2]
  warehouse_id            bigint NOT NULL
  cycle_count_id          bigint NOT NULL → cycle_counts (w) ON DELETE CASCADE
  location_id             bigint NOT NULL → locations (w)
  product_id              bigint NOT NULL → products
  lot_id                  bigint                             (lot)
  stock_status            text NOT NULL DEFAULT 'AVAILABLE'
  system_qty              qty NOT NULL                       CK >= 0
  counted_qty             qty                                CK >= 0
  variance_qty            numeric(18,4) GENERATED ALWAYS AS (counted_qty - system_qty) STORED
  status                  text NOT NULL DEFAULT 'PENDING'  CK IN ('PENDING','COUNTED','RECOUNT','ACCEPTED')
  counted_by              bigint → users
  counted_at              timestamptz
  note                    text
  UQ (cycle_count_id, location_id, product_id, lot_id, stock_status) NULLS NOT DISTINCT
  CK (status = 'PENDING' OR counted_qty IS NOT NULL)
  CK (status NOT IN ('COUNTED','ACCEPTED') OR (counted_by IS NOT NULL AND counted_at IS NOT NULL))
  IX (location_id, product_id) WHERE status <> 'ACCEPTED'    -- count lock lookup
```

### 3.7 Work Management

```sql
work_orders +upd [P1]
  warehouse_id            bigint NOT NULL → warehouses
  code                    text NOT NULL
  work_type               text NOT NULL  CK IN ('RECEIVE','QC','PUTAWAY','PICK','PACK','DISPATCH',
                            'MOVE','REPLENISH','COUNT')
  status                  text NOT NULL DEFAULT 'OPEN'  CK IN ('OPEN','ASSIGNED','IN_PROGRESS',
                            'PENDING_REVIEW','COMPLETED','CANCELLED')
  priority                smallint NOT NULL DEFAULT 5        CK BETWEEN 1 AND 10
  receipt_id              bigint → receipts (w)
  sales_order_id          bigint → sales_orders (w)
  shipment_id             bigint → shipments (w)
  return_order_id         bigint → return_orders (w)         -- [P2] ALTER TABLE
  cycle_count_id          bigint → cycle_counts (w)          -- [P2] ALTER TABLE
  requires_review         boolean NOT NULL DEFAULT false
  created_by              bigint NOT NULL → users
  assigned_to             bigint → users
  assigned_by             bigint → users
  completed_by            bigint → users
  reviewed_by             bigint → users
  due_at, assigned_at, started_at, completed_at, reviewed_at, cancelled_at   timestamptz
  cancel_reason           text
  note                    text
  UQ (warehouse_id, code)
  CK (num_nonnulls(receipt_id, sales_order_id, shipment_id, return_order_id, cycle_count_id)
      = CASE WHEN work_type IN ('MOVE','REPLENISH') THEN 0 ELSE 1 END)
  CK (CASE work_type
        WHEN 'RECEIVE'  THEN receipt_id IS NOT NULL OR return_order_id IS NOT NULL
        WHEN 'QC'       THEN receipt_id IS NOT NULL
        WHEN 'PUTAWAY'  THEN receipt_id IS NOT NULL OR return_order_id IS NOT NULL
        WHEN 'PICK'     THEN sales_order_id IS NOT NULL OR return_order_id IS NOT NULL
        WHEN 'PACK'     THEN sales_order_id IS NOT NULL
        WHEN 'DISPATCH' THEN shipment_id IS NOT NULL OR return_order_id IS NOT NULL
        WHEN 'COUNT'    THEN cycle_count_id IS NOT NULL
        ELSE true END)
  CK (status <> 'OPEN' OR assigned_to IS NULL)
  CK (status NOT IN ('ASSIGNED','IN_PROGRESS') OR (assigned_to IS NOT NULL AND assigned_by IS NOT NULL AND assigned_at IS NOT NULL))
  CK (status <> 'IN_PROGRESS' OR started_at IS NOT NULL)
  CK (status NOT IN ('PENDING_REVIEW','COMPLETED') OR (completed_by IS NOT NULL AND completed_at IS NOT NULL))
  CK (status <> 'CANCELLED' OR (cancelled_at IS NOT NULL AND cancel_reason IS NOT NULL))
  CK (reviewed_by IS NULL OR completed_by IS NULL OR reviewed_by <> completed_by) -- SD1
  CK (status <> 'PENDING_REVIEW' OR requires_review)
  CK (NOT requires_review OR status <> 'COMPLETED' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL))
  IX (warehouse_id, status, priority, due_at) WHERE status IN ('OPEN','ASSIGNED','IN_PROGRESS','PENDING_REVIEW')
  IX (warehouse_id, priority, due_at NULLS LAST, id) WHERE status = 'OPEN'
  IX (assigned_to, status) WHERE status IN ('ASSIGNED','IN_PROGRESS')
  IX (warehouse_id, work_type, status), IX (completed_by, completed_at)
  IX (receipt_id), IX (sales_order_id), IX (shipment_id), IX (return_order_id), IX (cycle_count_id) -- each WHERE NOT NULL

work_tasks [P1]                                              -- only for PUTAWAY, PICK, MOVE, REPLENISH
  warehouse_id            bigint NOT NULL
  work_order_id           bigint NOT NULL → work_orders (w)
  line_no                 integer NOT NULL                   CK >= 1
  source_balance_id       bigint NOT NULL → stock_balances (w)
  to_location_id          bigint → locations (w)
  expected_qty            qty NOT NULL                       CK > 0
  actual_qty              qty                                CK >= 0
  actual_to_location_id   bigint → locations (w)
  status                  text NOT NULL DEFAULT 'PENDING'  CK IN ('PENDING','COMPLETED','SKIPPED','CANCELLED')
  executed_by             bigint → users
  executed_at             timestamptz
  skip_reason             text
  receipt_line_id         bigint → receipt_lines (w)
  sales_order_line_id     bigint → sales_order_lines (w)
  return_line_id          bigint → return_order_lines (w)    -- [P2] ALTER TABLE
  UQ (work_order_id, line_no)
  CK (num_nonnulls(receipt_line_id, sales_order_line_id, return_line_id) <= 1)
  CK (actual_qty IS NULL OR actual_qty <= expected_qty)
  CK (status = 'COMPLETED' OR actual_qty IS NULL)
  CK (status <> 'COMPLETED' OR (actual_qty IS NOT NULL AND actual_to_location_id IS NOT NULL
                                AND executed_by IS NOT NULL AND executed_at IS NOT NULL))
  CK (status <> 'SKIPPED' OR (skip_reason IS NOT NULL AND executed_by IS NOT NULL AND executed_at IS NOT NULL))
  IX (work_order_id), IX (executed_by, executed_at)
  IX (source_balance_id) WHERE status IN ('PENDING','SKIPPED')
  IX (sales_order_line_id), IX (receipt_line_id), IX (return_line_id) -- each WHERE NOT NULL

operation_exceptions +upd [P1]
  warehouse_id            bigint NOT NULL → warehouses
  code                    text NOT NULL
  exception_type          text NOT NULL  CK IN ('SHORT_RECEIPT','OVER_RECEIPT','WRONG_ITEM','DAMAGED_GOODS',
                            'QC_FAILED','SHORT_PICK','LOCATION_EMPTY','COUNT_VARIANCE',
                            'MISSING_INVENTORY','DELIVERY_FAILED','OTHER')
  status                  text NOT NULL DEFAULT 'OPEN'  CK IN ('OPEN','RESOLVED','DISMISSED')
  work_order_id           bigint → work_orders (w)
  work_task_id            bigint → work_tasks (w)
  receipt_line_id         bigint → receipt_lines (w)
  shipment_id             bigint → shipments (w)
  product_id              bigint → products
  lot_id                  bigint                             (lot)
  location_id             bigint → locations (w)
  expected_qty            qty
  actual_qty              qty
  description             text NOT NULL
  reported_by             bigint NOT NULL → users
  reported_at             timestamptz NOT NULL DEFAULT now()
  resolution_type         text  CK IN ('RECOUNT','REALLOCATE','BACKORDER','ADJUSTMENT',
                            'SUPPLIER_RETURN','SCRAP','REDISPATCH','NO_ACTION','OTHER')
  resolution_note         text
  resolved_by             bigint → users
  resolved_at             timestamptz
  adjustment_id           bigint → inventory_adjustments (w)
  UQ (warehouse_id, code)
  CK (status = 'OPEN' OR (resolved_by IS NOT NULL AND resolved_at IS NOT NULL AND resolution_note IS NOT NULL))
  CK (status <> 'RESOLVED' OR resolution_type IS NOT NULL)
  IX (warehouse_id, status, reported_at DESC)
  IX (work_task_id), IX (work_order_id), IX (receipt_line_id), IX (shipment_id) -- each WHERE NOT NULL
```

### 3.8 Returns `[P2]`

```sql
return_orders +upd [P2]
  warehouse_id            bigint NOT NULL
  code                    text NOT NULL
  return_type             text NOT NULL  CK IN ('CUSTOMER','SUPPLIER')
  status                  text NOT NULL DEFAULT 'REQUESTED'  CK IN ('REQUESTED','APPROVED','IN_PROGRESS',
                            'COMPLETED','REJECTED','CANCELLED')
  partner_id              bigint NOT NULL → partners
  sales_order_id          bigint → sales_orders (w)          -- customer returns
  receipt_id              bigint → receipts (w)              -- supplier returns
  reason_code             text NOT NULL  CK IN ('DEFECTIVE','DAMAGED','WRONG_ITEM','EXPIRED',
                            'OVERSHIPPED','CUSTOMER_REMORSE','DELIVERY_FAILED','OTHER')
  location_id             bigint → locations (w)             -- customer returns: RETURNS location
  note                    text
  created_by              bigint NOT NULL → users
  approved_by             bigint → users
  approved_at             timestamptz
  completed_at            timestamptz
  cancel_reason           text                               -- also holds rejection reason
  UQ (warehouse_id, code)
  CK (return_type = 'CUSTOMER' OR sales_order_id IS NULL)
  CK (return_type = 'SUPPLIER' OR receipt_id IS NULL)
  CK (return_type <> 'CUSTOMER' OR status IN ('REQUESTED','REJECTED','CANCELLED') OR location_id IS NOT NULL)
  CK (approved_by IS NULL OR approved_by <> created_by)      -- SD3
  CK (status NOT IN ('APPROVED','IN_PROGRESS','COMPLETED') OR approved_by IS NOT NULL)
  CK (status NOT IN ('REJECTED','CANCELLED') OR cancel_reason IS NOT NULL)
  IX (warehouse_id, status), IX (partner_id), IX (sales_order_id)

return_order_lines [P2]
  warehouse_id            bigint NOT NULL
  return_order_id         bigint NOT NULL → return_orders (w) ON DELETE CASCADE
  line_no                 integer NOT NULL                   CK >= 1
  product_id              bigint NOT NULL → products
  lot_id                  bigint                             (lot)
  sales_order_line_id     bigint → sales_order_lines (w)
  expected_qty            qty NOT NULL                       CK > 0
  actual_qty              qty NOT NULL DEFAULT 0             CK >= 0
  disposition             text  CK IN ('RESTOCK','QUARANTINE','SCRAP') -- customer lines only
  note                    text
  UQ (return_order_id, line_no), UQ (warehouse_id, product_id, id)
```

### 3.9 Maintenance (`assets` `[P2]`; rest `[P3]`)

```sql
assets +upd [P2]
  warehouse_id            bigint NOT NULL → warehouses
  code                    text NOT NULL
  name                    text NOT NULL
  asset_type              text NOT NULL  CK IN ('FORKLIFT','PALLET_JACK','SCANNER','PRINTER',
                            'CONVEYOR','RACKING','VEHICLE','OTHER')
  serial_number           text
  license_plate           text                               UQ WHERE NOT NULL
  capacity_kg             numeric(10,2)                      CK > 0
  status                  text NOT NULL DEFAULT 'AVAILABLE'  CK IN ('AVAILABLE','IN_MAINTENANCE','OUT_OF_SERVICE','RETIRED')
  commissioned_on         date
  note                    text
  UQ (warehouse_id, code)
  CK (asset_type <> 'VEHICLE' OR license_plate IS NOT NULL)
  IX (warehouse_id, asset_type, status)

asset_assignments [P3]
  warehouse_id            bigint NOT NULL
  asset_id                bigint NOT NULL → assets (w)
  user_id                 bigint NOT NULL → users
  assigned_by             bigint NOT NULL → users
  assigned_at             timestamptz NOT NULL DEFAULT now()
  released_at             timestamptz
  CK (released_at IS NULL OR released_at >= assigned_at)
  UQ (asset_id) WHERE released_at IS NULL
  IX (user_id) WHERE released_at IS NULL

maintenance_plans +upd [P3]
  warehouse_id            bigint NOT NULL
  asset_id                bigint NOT NULL → assets (w)
  title                   text NOT NULL
  description             text
  interval_days           integer NOT NULL                   CK > 0
  lead_days               integer NOT NULL DEFAULT 7         CK >= 0
  next_due_date           date NOT NULL
  last_completed_on       date
  is_active               boolean NOT NULL DEFAULT true
  created_by              bigint NOT NULL → users
  IX (is_active, next_due_date)

maintenance_orders +upd [P3]
  warehouse_id            bigint NOT NULL
  code                    text NOT NULL
  asset_id                bigint NOT NULL → assets (w)
  plan_id                 bigint → maintenance_plans (w)
  order_type              text NOT NULL  CK IN ('PREVENTIVE','CORRECTIVE','INSPECTION')
  status                  text NOT NULL DEFAULT 'REQUESTED'  CK IN ('REQUESTED','APPROVED','ASSIGNED',
                            'IN_PROGRESS','WAITING_PARTS','COMPLETED','CLOSED','REJECTED','CANCELLED')
  priority                smallint NOT NULL DEFAULT 5        CK BETWEEN 1 AND 10
  title                   text NOT NULL
  description             text
  requested_by            bigint NOT NULL → users
  requested_at            timestamptz NOT NULL DEFAULT now()
  approved_by             bigint → users
  approved_at             timestamptz
  assigned_to             bigint → users
  assigned_by             bigint → users
  assigned_at             timestamptz
  external_vendor         text
  scheduled_date          date
  started_at              timestamptz
  completed_by            bigint → users
  completed_at            timestamptz
  verified_by             bigint → users
  verified_at             timestamptz
  downtime_started_at     timestamptz
  downtime_ended_at       timestamptz
  resolution_note         text
  cancel_reason           text
  UQ (warehouse_id, code)
  CK (verified_by IS NULL OR completed_by IS NULL OR verified_by <> completed_by) -- SD4
  CK (status NOT IN ('APPROVED','ASSIGNED','IN_PROGRESS','WAITING_PARTS','COMPLETED','CLOSED') OR approved_by IS NOT NULL)
  CK (status NOT IN ('ASSIGNED','IN_PROGRESS','WAITING_PARTS') OR (assigned_to IS NOT NULL OR external_vendor IS NOT NULL))
  CK (status NOT IN ('COMPLETED','CLOSED') OR (completed_by IS NOT NULL AND completed_at IS NOT NULL))
  CK (status <> 'CLOSED' OR (verified_by IS NOT NULL AND verified_at IS NOT NULL))
  CK (status NOT IN ('REJECTED','CANCELLED') OR cancel_reason IS NOT NULL)
  CK (downtime_ended_at IS NULL OR (downtime_started_at IS NOT NULL AND downtime_ended_at >= downtime_started_at))
  IX (warehouse_id, status, priority), IX (asset_id, created_at DESC), IX (assigned_to, status)

maintenance_order_parts [P3]
  warehouse_id            bigint NOT NULL
  maintenance_order_id    bigint NOT NULL → maintenance_orders (w) ON DELETE CASCADE
  product_id              bigint → products                  -- NULL = free-text part
  description             text NOT NULL
  qty                     qty NOT NULL                       CK > 0
  unit_cost               numeric(18,4) NOT NULL DEFAULT 0   CK >= 0
  created_by              bigint NOT NULL → users
  IX (maintenance_order_id)
```

### 3.10 Audit `[P1]`

```sql
audit_logs [P1]  append-only
  warehouse_id            bigint → warehouses                -- NULL for global events
  actor_id                bigint NOT NULL → users
  entity_type             text NOT NULL                      CK length(trim(entity_type)) > 0
  entity_id               bigint
  action                  text NOT NULL                      CK length(trim(action)) > 0
  from_status             text
  to_status               text
  details                 jsonb
  IX (entity_type, entity_id, id), IX (warehouse_id, created_at DESC), IX (actor_id, created_at DESC)
```

### 3.11 Triggers, Views & Phase 2/3 Additions

| Function | Applied To | Purpose |
|---|---|---|
| `set_updated_at` | Every `+upd` table | Maintain `updated_at` |
| `forbid_update_delete` | `stock_ledger`, `audit_logs`, `shipment_events` | Append-only (also blocks `TRUNCATE`) |
| `forbid_delete` | All other tables except line tables & `refresh_tokens` | Prevent hard deletes |
| `forbid_delete_unless_draft` | `purchase_orders`, `sales_orders`, `inventory_adjustments` | `DRAFT`-only deletion (lines cascade) |
| `stock_ledger_before_insert` | `stock_ledger` | Lock balance, copy identity, apply delta, set `balance_after` |
| `stock_balances_guard` | `stock_balances` | Reject `on_hand_qty` changes outside ledger trigger; immutable identity |
| `product_uoms_base_row` | `products`, `product_uoms` | Deferred: exactly one base row with `base_qty = 1` |
| `package_items_same_order` | `package_items` | Line's `sales_order_id` = shipment's `sales_order_id` |
| `work_tasks_source_consistency` | `work_tasks` | Order type is `PUTAWAY`/`PICK`/`MOVE`/`REPLENISH`; product & document match |
| `lot_required` | `receipt_lines`, `inventory_adjustment_lines`, `return_order_lines`, `stock_balances` | Enforce lot/expiry when product requires it |
| `work_orders_status_guard` | `work_orders` (recommended) | Enforce valid transitions in Section 4 |

```sql
CREATE VIEW v_stock_available AS
SELECT warehouse_id, product_id, lot_id, location_id, on_hand_qty - reserved_qty AS available_qty
FROM stock_balances
WHERE status = 'AVAILABLE' AND on_hand_qty > reserved_qty;

CREATE VIEW v_user_workload AS
SELECT wo.warehouse_id, wo.assigned_to AS user_id,
       count(*) FILTER (WHERE wo.status = 'ASSIGNED')    AS assigned_orders,
       count(*) FILTER (WHERE wo.status = 'IN_PROGRESS') AS in_progress_orders,
       count(*) FILTER (WHERE wo.due_at < now())         AS overdue_orders,
       coalesce(sum(t.pending_tasks), 0)                 AS pending_tasks
FROM work_orders wo
LEFT JOIN LATERAL (
  SELECT count(*) AS pending_tasks FROM work_tasks k
  WHERE k.work_order_id = wo.id AND k.status = 'PENDING'
) t ON true
WHERE wo.status IN ('ASSIGNED','IN_PROGRESS')
GROUP BY wo.warehouse_id, wo.assigned_to;
```

> **Phase 2 `ALTER TABLE` additions (nullable, no data rewrite):** `shipments.delivery_trip_id`, `shipments.stop_sequence`, `work_orders.return_order_id`, `work_orders.cycle_count_id`, `work_tasks.return_line_id`, `inventory_adjustments.cycle_count_id`.

---

## 4. Status Lifecycles

Transitions are enforced by the service layer (and optionally `work_orders_status_guard`), each writing an `audit_logs` row.

### 4.1 Purchase Order
`DRAFT`, `ISSUED`, `PARTIALLY_RECEIVED`, **`COMPLETED`**, **`CANCELLED`**

| From → To | Trigger / Actor | Guard & Effect |
|---|---|---|
| `DRAFT → ISSUED` | `PROCUREMENT` | ≥ 1 line; sets `issued_by`, `issued_at` |
| `DRAFT → CANCELLED` | `PROCUREMENT` | `DRAFT` may also be deleted |
| `ISSUED → PARTIALLY_RECEIVED` | System | First receipt line `received_qty > 0` |
| `ISSUED / PARTIALLY_RECEIVED → COMPLETED` | System or `PRO`/`SUP`/`WM` | All lines received, or close short (note in `audit_logs.details`) |
| `ISSUED → CANCELLED` | `PROCUREMENT` or `WM` | Only while all `received_qty = 0` |

### 4.2 Receipt & Receipt-Line QC
- **Receipt:** `OPEN`, **`CLOSED`**, **`CANCELLED`**. `OPEN → CLOSED` on finish (`closed_at`); `OPEN → CANCELLED` only if no line posted or all reversed.
- **Receipt-line `qc_status`:** `NOT_REQUIRED`, `PENDING` → **`PASSED`**, **`PARTIAL`**, **`FAILED`**. Only `QC_INSPECTOR`/`WM` transitions `PENDING`; `accepted_qty + rejected_qty = received_qty`.

### 4.3 Sales Order
`DRAFT`, `CONFIRMED`, `ALLOCATED`, `PICKING`, `PICKED`, `PARTIALLY_SHIPPED`, `SHIPPED`, **`DELIVERED`**, **`CANCELLED`**

| From → To | Trigger / Actor | Guard & Effect |
|---|---|---|
| `DRAFT → CONFIRMED` | `SALES` | ≥ 1 line; `ship_to_address` filled |
| `DRAFT → CANCELLED` | `SALES` | `DRAFT` may also be deleted |
| `CONFIRMED → ALLOCATED` | Allocation run | ≥ 1 pick task created; shortage stays backorder |
| `ALLOCATED → PICKING` | System | First pick task `COMPLETED` |
| `PICKING → PICKED` | System or `WM` | All lines `picked + cancelled = ordered`, or manager partial release |
| `PICKING / PICKED → PARTIALLY_SHIPPED` | System | Shipment `SHIPPED` with open lines remaining |
| `PICKED / PARTIALLY_SHIPPED → SHIPPED` | System | All lines `shipped + cancelled = ordered` |
| `SHIPPED → DELIVERED` | System | All non-cancelled shipments `DELIVERED` |
| `CONFIRMED / ALLOCATED / PICKING → CANCELLED` | `SALES` (`WM` if allocated) | Cancel pending tasks, release reservations; staged stock moved back via `MOVE` |

### 4.4 Work Order
`OPEN`, `ASSIGNED`, `IN_PROGRESS`, `PENDING_REVIEW`, **`COMPLETED`**, **`CANCELLED`**

| From → To | Trigger / Actor | Guard & Effect |
|---|---|---|
| `(new) → OPEN` | System / Manual | Creator recorded |
| `OPEN → ASSIGNED` | `SUP`/`WM` or `OP` claim | Assignee holds required role; claiming requires `allows_self_assignment` |
| `OPEN → IN_PROGRESS` | Operator (ad-hoc doc) | `assigned_to = assigned_by = starter` |
| `ASSIGNED → OPEN` | Planner | Clears assignment |
| `ASSIGNED / IN_PROGRESS → (reassign)` | Planner | Audit row with from/to + reason; executed tasks keep `executed_by` |
| `ASSIGNED → IN_PROGRESS` | Assignee (1st scan) | Sets `started_at` |
| `IN_PROGRESS → COMPLETED` | Assignee | No `PENDING` task left; `requires_review = false`; sets `completed_*` |
| `IN_PROGRESS → PENDING_REVIEW` | Assignee | `requires_review = true` |
| `PENDING_REVIEW → COMPLETED` | Reviewer | `reviewed_by <> completed_by` and `<>` all `task.executed_by` |
| `PENDING_REVIEW → IN_PROGRESS` | Reviewer (rework) | Document-driven types only; clears `completed_*` |
| `OPEN / ASSIGNED / IN_PROGRESS → CANCELLED` | `SUP` / `WM` | Reason mandatory; only if 0 `COMPLETED` tasks; releases reservations |
| `IN_PROGRESS → COMPLETED / PENDING_REVIEW` | `SUP` / `WM` (close short) | Used when some tasks executed; remaining tasks `CANCELLED` |

### 4.5 Work Task
`PENDING`, **`COMPLETED`**, `SKIPPED`, **`CANCELLED`**

| From → To | Trigger / Actor | Guard & Effect |
|---|---|---|
| `PENDING → COMPLETED` | Assignee | `actual_qty <= expected_qty`; releases reservation, posts ledger, updates counters; under-qty raises `SHORT_PICK` |
| `PENDING → SKIPPED` | Assignee | Reason mandatory; raises exception (`LOCATION_EMPTY`); **keeps reservation** |
| `SKIPPED → PENDING` | `SUPERVISOR` | Retry after recount; clears `executed_*` and `skip_reason` |
| `PENDING / SKIPPED → CANCELLED` | Planner / Order cancel | Releases reservation |

### 4.6 Shipment & Delivery Trip
- **Delivery Trip (`[P2]`):** `PLANNED` → `LOADING` → `IN_TRANSIT` (all shipments `SHIPPED`) → **`COMPLETED`** (all shipments terminal) / **`CANCELLED`**.
- **Shipment:** `PACKING`, `PACKED`, `SHIPPED`, **`DELIVERED`**, `FAILED`, **`RETURNED`**, **`CANCELLED`**.

| From → To | Trigger / Actor | Guard & Effect |
|---|---|---|
| `PACKING → PACKED` | Packer | ≥ 1 package; all items belong to SO |
| `PACKING / PACKED → CANCELLED` | `SUPERVISOR` | Package rows kept as history; goods stay staged |
| `PACKED → SHIPPED` | Dispatch operator | Carrier XOR trip; posts `SHIPMENT` ledger; sets `shipped_*` |
| `SHIPPED → DELIVERED` | Driver (POD) / Carrier | Sets `delivered_at`, POD fields |
| `SHIPPED → FAILED` | Driver / Carrier | `failure_reason`; raises `DELIVERY_FAILED` |
| `FAILED → SHIPPED` | `SUPERVISOR` | Re-dispatch on new trip/carrier (no stock move) |
| `FAILED → RETURNED` | `SUPERVISOR` | Creates customer return order (`DELIVERY_FAILED`) |

### 4.7 Return Order `[P2]`
`REQUESTED`, `APPROVED`, `IN_PROGRESS`, **`COMPLETED`**, **`REJECTED`**, **`CANCELLED`**
- `REQUESTED → APPROVED / REJECTED` (`WM`, `<> requester`).
- `APPROVED → IN_PROGRESS` (first `RECEIVE` or `PICK` work order).
- `IN_PROGRESS → COMPLETED` (customer: all lines have disposition; supplier: all lines `actual_qty = expected_qty` or closed short).
- `REQUESTED / APPROVED → CANCELLED` (requester or `WM`, reason mandatory).

### 4.8 Adjustment, Cycle Count & Exception
- **Adjustment:** `DRAFT → PENDING_APPROVAL → POSTED` (`approver <> creator`) or `REJECTED`; `DRAFT → POSTED` if `approval_required = false`; `DRAFT / PENDING_APPROVAL → CANCELLED`.
- **Cycle Count (`[P2]`):** `PLANNED → COUNTING` (snapshot + `COUNT` order) → `RECONCILING` → **`COMPLETED`** (all lines `ACCEPTED`, adjustment posted). `RECONCILING → COUNTING` on recount. Count line: `PENDING → COUNTED → ACCEPTED` (auto if variance = 0) or `RECOUNT → COUNTED`.
- **Exception:** `OPEN → RESOLVED` (`resolution_type` + note) or `DISMISSED` (note).

### 4.9 Maintenance Order & Asset `[P3]`
- **Asset:** `AVAILABLE ↔ IN_MAINTENANCE` (orders), `AVAILABLE ↔ OUT_OF_SERVICE` (`WM`), any → **`RETIRED`**.
- **Maintenance Order:** `(new) → REQUESTED` (corrective) or `APPROVED` (preventive plan) → `APPROVED` (`WM`) → `ASSIGNED` (`SUP`) → `IN_PROGRESS` (`TECH`, sets `IN_MAINTENANCE` & `downtime_started_at`) ↔ `WAITING_PARTS` → `COMPLETED` (`downtime_ended_at`) → **`CLOSED`** (verifier `<> completed_by`, asset `AVAILABLE`, advances plan) or `IN_PROGRESS` (rework).

---

## 5. Transaction Rules

### 5.1 General Rules
- **Isolation:** `READ COMMITTED` + explicit row locks. Retry `SQLSTATE 40P01` / `40001` up to 3 times.
- **Lock Order (deadlock prevention):** (1) document/work-order header → (2) lines/tasks by ascending `id` → (3) `stock_balances` by ascending `id` → (4) `stock_ledger` inserts in ascending `balance_id` order.
- **Reserve release before on-hand reduction:** `reserved_qty <= on_hand_qty` is non-deferrable; always decrement `reserved_qty` before posting negative `qty_change`.
- **Idempotency:** Conditional updates (`UPDATE ... WHERE id = :id AND status = :expected RETURNING ...`). Zero rows = stale/already done.
- **`SKIP LOCKED`:** Only for claiming `work_orders`, never for stock rows.

### 5.2 Ledger-Driven Balances (Core Invariant)

```sql
CREATE FUNCTION stock_ledger_before_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE b stock_balances%ROWTYPE;
BEGIN
  SELECT * INTO b FROM stock_balances WHERE id = NEW.balance_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'balance % not found', NEW.balance_id; END IF;
  NEW.warehouse_id := b.warehouse_id;
  NEW.location_id  := b.location_id;
  NEW.product_id   := b.product_id;
  NEW.lot_id       := b.lot_id;
  NEW.stock_status := b.status;

  PERFORM set_config('wms.ledger_write', 'on', true);
  UPDATE stock_balances
  SET on_hand_qty = on_hand_qty + NEW.qty_change, version = version + 1, updated_at = now()
  WHERE id = b.id;
  PERFORM set_config('wms.ledger_write', 'off', true);

  NEW.balance_after := b.on_hand_qty + NEW.qty_change;
  RETURN NEW;
END $$;

CREATE TRIGGER trg_stock_ledger_bi BEFORE INSERT ON stock_ledger
FOR EACH ROW EXECUTE FUNCTION stock_ledger_before_insert();

CREATE FUNCTION stock_balances_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.on_hand_qty <> 0 THEN RAISE EXCEPTION 'new balances start at zero'; END IF;
    RETURN NEW;
  END IF;
  IF NEW.on_hand_qty IS DISTINCT FROM OLD.on_hand_qty
     AND current_setting('wms.ledger_write', true) IS DISTINCT FROM 'on' THEN
    RAISE EXCEPTION 'on_hand_qty can only change through stock_ledger';
  END IF;
  IF (NEW.warehouse_id, NEW.location_id, NEW.product_id, NEW.lot_id, NEW.status)
     IS DISTINCT FROM (OLD.warehouse_id, OLD.location_id, OLD.product_id, OLD.lot_id, OLD.status) THEN
    RAISE EXCEPTION 'balance identity is immutable';
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER trg_stock_balances_guard BEFORE INSERT OR UPDATE ON stock_balances
FOR EACH ROW EXECUTE FUNCTION stock_balances_guard();
```

**Caller pattern:** (1) Upsert balances (`ON CONFLICT ON CONSTRAINT uq_stock_balance DO NOTHING`, then `SELECT id`), (2) generate `txn_id`, (3) insert ledger rows in ascending `balance_id` order (`-q` source, `+q` dest for moves), (4) update document/tasks/audit.

### 5.3 Reservations & Tasks

```sql
-- Atomic reserve on task creation:
UPDATE stock_balances
SET reserved_qty = reserved_qty + :q, version = version + 1, updated_at = now()
WHERE id = :balance_id AND status = 'AVAILABLE' AND on_hand_qty - reserved_qty >= :q
RETURNING id;
```

- **Complete task:** Conditional `UPDATE work_tasks ... WHERE status = 'PENDING'` → release `expected_qty` reservation → insert `-actual` / `+actual` ledger rows → update `sales_order_lines` (`reserved_qty -= expected`, `picked_qty += actual`) → if `actual < expected` raise `SHORT_PICK` → audit → finish work order if no open tasks remain.
- **Skip task:** Set `SKIPPED`, **keep** `reserved_qty`, raise exception.
- **Cancel task:** `reserved_qty -= expected_qty` (and `sales_order_lines.reserved_qty` for `PICK`).

### 5.4 Allocation (SO Confirm / Periodic Job)

```sql
SELECT b.id, b.on_hand_qty - b.reserved_qty AS available
FROM stock_balances b
JOIN locations l ON l.id = b.location_id AND l.is_pickable AND l.is_active
LEFT JOIN lots lo ON lo.id = b.lot_id
WHERE b.warehouse_id = :wh AND b.product_id = :product AND b.status = 'AVAILABLE'
  AND b.on_hand_qty > b.reserved_qty
  AND (lo.expiry_date IS NULL OR lo.expiry_date > current_date)
  AND NOT EXISTS (
    SELECT 1 FROM cycle_count_lines c
    WHERE c.location_id = b.location_id AND c.product_id = b.product_id
      AND c.lot_id IS NOT DISTINCT FROM b.lot_id AND c.status <> 'ACCEPTED'
  )
ORDER BY lo.expiry_date NULLS LAST, l.pick_sequence NULLS LAST, b.id
FOR UPDATE OF b;
```

### 5.5 Key Operation Rules
- **Receiving:** Lock receipt (`OPEN`) + PO line → enforce `over_receipt_pct` → find/create lot → upsert `receipt_line` → post `RECEIPT +q` (`QC_HOLD` or `AVAILABLE`) → update PO line & PO status → ensure open `QC` / `PUTAWAY` work order. Reversing a line while `OPEN` posts negative `RECEIPT` only if unreserved.
- **QC:** Lock `PENDING` line → `QC_ACCEPT` (`QC_HOLD → AVAILABLE`) + `QC_REJECT` (`QC_HOLD → QUARANTINE`) → if `rejected > 0` raise `QC_FAILED`; extend `PUTAWAY` work order with accepted qty.
- **Putaway / Move / Replenish:** Putaway destinations cannot be `RECEIVING` or `STAGING`; `MOVE` from `STAGING` only for order put-back.
- **Packing & Shipping:** Pack caps `sum(package_items.qty)` across non-cancelled shipments at `picked_qty` (no stock move). Ship locks `PACKED` shipment, locks staging balances `FOR UPDATE`, posts `SHIPMENT -q`, increments `shipped_qty`. Short staging balance aborts and raises `MISSING_INVENTORY`.
- **Adjustments & Cycle Counts:** Adjustment decreasing below `reserved_qty` fails (planner must cancel/redo open tasks first). Cycle count variance adjustment = `counted_qty - current on_hand_qty` under lock (not snapshot).
- **Work Claiming & Reassignment:**

```sql
-- Self-claim next OPEN work order
UPDATE work_orders
SET status = 'ASSIGNED', assigned_to = :me, assigned_by = :me, assigned_at = now()
WHERE id = (
  SELECT id FROM work_orders
  WHERE warehouse_id = :wh AND status = 'OPEN' AND work_type = ANY(:allowed_types)
  ORDER BY priority, due_at NULLS LAST, id
  FOR UPDATE SKIP LOCKED LIMIT 1
)
RETURNING *;

-- Planner reassign (returns previous_assignee for audit_logs)
WITH old AS (SELECT id, assigned_to FROM work_orders WHERE id = :id FOR UPDATE)
UPDATE work_orders w
SET assigned_to = :user, assigned_by = :planner, assigned_at = now(),
    status = CASE WHEN w.status = 'OPEN' THEN 'ASSIGNED' ELSE w.status END
FROM old
WHERE w.id = old.id AND w.status IN ('OPEN','ASSIGNED','IN_PROGRESS')
RETURNING old.assigned_to AS previous_assignee;
```

### 5.6 Nightly & CI Integrity Checks (All Must Return 0 Rows)

```sql
-- (a) Balance = sum of ledger
SELECT b.id FROM stock_balances b
LEFT JOIN (SELECT balance_id, sum(qty_change) AS s FROM stock_ledger GROUP BY balance_id) l ON l.balance_id = b.id
WHERE b.on_hand_qty <> coalesce(l.s, 0);

-- (b) Reservations = open tasks
SELECT b.id FROM stock_balances b
LEFT JOIN work_tasks t ON t.source_balance_id = b.id AND t.status IN ('PENDING','SKIPPED')
GROUP BY b.id, b.reserved_qty
HAVING b.reserved_qty <> coalesce(sum(t.expected_qty), 0);

-- (c) Moves net to zero per txn_id
SELECT txn_id FROM stock_ledger
WHERE movement_type IN ('QC_ACCEPT','QC_REJECT','PUTAWAY','PICK','MOVE','REPLENISH')
GROUP BY txn_id HAVING sum(qty_change) <> 0;

-- (d) SO line counters match tasks and packages (run task & package sums in separate subqueries in prod)
SELECT l.id FROM sales_order_lines l
LEFT JOIN (SELECT sales_order_line_id, sum(expected_qty) AS res FROM work_tasks WHERE status IN ('PENDING','SKIPPED') GROUP BY 1) t
  ON t.sales_order_line_id = l.id
LEFT JOIN (SELECT pi.sales_order_line_id, sum(pi.qty) AS shp FROM package_items pi
           JOIN packages p ON p.id = pi.package_id
           JOIN shipments s ON s.id = p.shipment_id AND s.status IN ('SHIPPED','DELIVERED','FAILED','RETURNED')
           GROUP BY 1) p ON p.sales_order_line_id = l.id
WHERE l.reserved_qty <> coalesce(t.res, 0) OR l.shipped_qty <> coalesce(p.shp, 0);
```

---

## 6. Schema Migration Review (22 Existing → 41 Target Tables)

### 6.1 Summary of Changes to 22 Existing Tables
- **Kept / Modified (18):** `warehouses`, `users` (drop `role`, add `is_system_admin`, `is_service_account`), `refresh_tokens`, `locations` (`zone_type` → `location_type`, drop `DOCK`, add `RETURNS`, `pick_sequence`), `categories`, `products` (drop `uom`/`barcode`/`reorder_point`, add `base_uom`, `requires_expiry`), `partners`, `lots` (drop `qc_status`/`is_active`), `stock_balances` (ledger-driven), `stock_ledger` (`txn_id`, `source_type/id/code`, new movement types), `purchase_orders`, `purchase_order_lines` (`over_receipt_pct`), `receipts`, `receipt_lines`, `sales_orders`, `sales_order_lines` (`cancelled_qty`), `shipments` (POD, carrier XOR trip), `audit_logs` (`from_status`/`to_status`, `jsonb details`, `actor_id NOT NULL`).
- **Merged / Replaced (3):** `user_warehouses` → `user_warehouse_roles`; `warehouse_tasks` → `work_orders`; `warehouse_task_lines` → `work_tasks`.
- **Removed (1):** `shipment_lines` → `packages` + `package_items`.
- **New Tables (20):** 8 `[P1]` (`document_counters`, `uoms`, `product_uoms`, `inventory_adjustments`, `inventory_adjustment_lines`, `operation_exceptions`, `packages`, `package_items`), 8 `[P2]`, 4 `[P3]`.

### 6.2 Migration Order
1. Backup; create `qty` domain, empty `[P1]` tables, and trigger functions (guards disabled).
2. If switching PKs to `uuid`, build ID-mapping tables and rewrite FKs.
3. Backfill `user_warehouse_roles` (`SUPER_ADMIN`/`ADMIN` → `is_system_admin`, map legacy roles) and seed service account.
4. Create `uoms` and base `product_uoms` rows from old `products.uom` / `barcode`.
5. Backfill `stock_ledger` (`txn_id`, mapped types), enable guards, run checks 5.6 (a) & (c).
6. Convert `warehouse_tasks` / `warehouse_task_lines` → `work_orders` / `work_tasks` (old `CYCLE_COUNT` → `cycle_counts` + `cycle_count_lines`); rebuild `reserved_qty`; run check 5.6 (b).
7. Convert `shipment_lines` → default `CARTON` per shipment + `package_items`; run check 5.6 (d).
8. Apply new `CHECK`s (`NOT VALID` → `VALIDATE CONSTRAINT`).
9. Cut over app services; drop legacy columns/tables after one release.

---

## 7. Implementation Roadmap

### Phase 1: MVP (29 Tables)
| Milestone | Scope | Tables |
|---|---|---|
| **M1 Foundation** | Auth, per-warehouse roles, service account, doc counters, audit log, generic triggers | `warehouses`, `users`, `user_warehouse_roles`, `refresh_tokens`, `document_counters`, `audit_logs` |
| **M2 Master Data** | CRUD + CSV import | `categories`, `uoms`, `products`, `product_uoms`, `partners`, `lots`, `locations` |
| **M3 Inventory Core** | Balances, ledger triggers, adjustments + approval, CI integrity checks | `stock_balances`, `stock_ledger`, `inventory_adjustments`, `inventory_adjustment_lines` |
| **M4 Work Engine** | Work orders/tasks, assign/reassign/cancel/close-short, review, My Work, Manager Board, exceptions | `work_orders`, `work_tasks`, `operation_exceptions` |
| **M5 Inbound** | PO, receiving w/ lots, QC, putaway work orders | `purchase_orders`, `purchase_order_lines`, `receipts`, `receipt_lines` |
| **M6 Outbound** | SO, allocation, pick, pack into cartons/pallets, ship w/ carrier + tracking | `sales_orders`, `sales_order_lines`, `shipments`, `packages`, `package_items` |
| **M7 Hardening** | Concurrency tests (parallel pick/ship/adjust/claim), role tests, backup/restore drill | — |

- **MVP DoD:** All 4 checks in 5.6 return 0 rows after randomized concurrency tests; all Section 4 MVP transitions tested; SoD `CHECK`s verified.
- **Fast-cut options if time is tight:** Auto-create/auto-start `RECEIVE`/`QC`/`DISPATCH` work orders by acting user; 1 default package per shipment; leave `shipments.carrier_id` empty until Phase 2.

### Phase 2 (+8 Tables) & Phase 3 (+4 Tables)
- **Phase 2:** `cycle_counts`, `cycle_count_lines`, `replenishment_rules`, `return_orders`, `return_order_lines`, `assets`, `delivery_trips`, `shipment_events` + Section 3.11 `ALTER TABLE`s + self-claim + RLS (`app.warehouse_ids`) + reporting views (`v_work_overdue`, `v_lot_trace`).
- **Phase 3:** `asset_assignments`, `maintenance_plans`, `maintenance_orders`, `maintenance_order_parts` + preventive scheduler + downtime reports.
- **Later (no schema yet):** Waves (`wave_id`), cartonization, serial numbers, inter-warehouse transfers, labor SLAs, carrier API, valuation, monthly partitioning of `stock_ledger` and `audit_logs`.

---

## 8. Key Design Edge Cases & Reversible Decisions

- **`SKIPPED` task keeps reservation:** Prevents allocation from re-picking a ghost/empty bin before recount/adjustment.
- **Staged stock ownership:** Fungible per `(location, product, lot)`; order ownership is arithmetic (`picked_qty - shipped_qty`), verified by check 5.6 (d).
- **Cancelled shipments:** `packages` remain as history; packed-qty sums exclude `CANCELLED` shipments.
- **Supplier return dispatch:** Uses `DISPATCH` work order on `return_order_id` + `SUPPLIER_RETURN` ledger; `shipments` stays SO-only.
- **Reversible choices:**
  1. `bigint` identity PKs → `uuid DEFAULT uuidv7()` if offline IDs needed.
  2. `SUPERVISOR` vs `WAREHOUSE_MANAGER` → assign both roles to one person in small teams.
