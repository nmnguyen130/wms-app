# WMS database

This package owns the `wms` schema and the `public.wms_alembic_version` migration marker. It requires PostgreSQL 15 or later. Run commands from the workspace root.

```powershell
python -m venv backend/wms_db/.venv
backend/wms_db/.venv/Scripts/python.exe -m pip install -r backend/wms_db/requirements.txt
$env:WMS_DATABASE_URL = "<postgresql+psycopg URL for the greenfield database>"
backend/wms_db/.venv/Scripts/python.exe -m alembic -c backend/wms_db/alembic.ini upgrade head
backend/wms_db/.venv/Scripts/python.exe -m backend.wms_db.seed
```

Add `--demo` to the seed command for two demonstration warehouses and opening stock. The baseline does not import legacy data. Its SQL migration snapshots are versioned independently of the SQLAlchemy models.

## Database roles

Run migrations as the database/schema owner. Pre-create the cluster-wide `wms_runtime NOLOGIN` role if the migration owner cannot create roles. Grant that role to the trusted runtime login. It can read operational tables and projections and execute the public operations below. The migration owner or a separately provisioned planning role authors master data and workflow documents. Grant planning roles the applicable source-table privileges and sequence usage. Trusted writers can use transaction-local `wms.actor_id` and `wms.request_id` settings to attribute master and document changes. The runtime application authenticates its operators and passes their WMS actor IDs.

## Posting contract

| Function | Inputs after request key and actor |
|---|---|
| `wms.post_stock` | Operation, typed source detail ID, JSON array of stock legs. Use null source for `MOVE`. For `REVERSE`, supply the original posting ID and omit the legs. |
| `wms.reserve_stock` | Sales line ID or transfer line ID, with the other null, positive base quantity, optional expiry. |
| `wms.allocate_stock` | Reservation ID and positive base quantity. Returns the allocation IDs in pick order. |
| `wms.release_stock` | Reservation ID and optional expiry-only flag. Run expiry release for overdue reservations, which continue to hold stock until release commits. |
| `wms.confirm_pick` | Allocation ID, staging location ID, picked base quantity, optional wave ID. A short pick leaves the short quantity open for reallocation or release. |
| `wms.pack_stock` | Open package ID, confirmed pick ID, positive base quantity. |
| `wms.ship_item` | Packed package item ID. Call for all items in one database transaction when a shipment must be confirmed atomically. |

Use a distinct stable request key for each business action. An exact retry returns its earlier result. A debit leg contains `position_id` and negative `qty`. A movement credit contains `copy_position_id`, destination `location_id`, and positive `qty`. External receipts and positive variances instead supply `sku_id` plus applicable `lot_id` and `serial_id`. A leg may supply `uom` when entering a quantity in a SKU-specific unit. Enter dispatch debits in base units and supply their `allocation_id`. Optional credit dimensions include `lpn_id` and `stock_status`. Send all legs of an LPN relocation in one call. Create and release or approve the relevant document before posting. Correct completed work through compensating postings in reverse workflow order when later stock movement depends on it.

Check projections in `wms.available_to_promise`, `wms.reservation_progress`, `wms.receipt_progress`, `wms.transfer_progress`, and `wms.shipment_progress`. A healthy `wms.stock_reconciliation` returns zero rows.

## Verification

Point the tests at an empty disposable database. They run upgrade, downgrade, and re-upgrade and exercise concurrent operations in distinct sessions.

```powershell
$env:WMS_TEST_DATABASE_URL = "<postgresql+psycopg URL for the disposable database>"
backend/wms_db/.venv/Scripts/python.exe -m pytest -c backend/wms_db/pytest.ini
```
