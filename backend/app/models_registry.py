from app.core.audit import AuditLog
from app.core.database import Base, IdempotencyRecord
from app.core.outbox import OutboxEvent
from app.modules.auth.model import RefreshToken, User, user_warehouses
from app.modules.catalog.model import Category, Lot, Partner, Product
from app.modules.inbound.model import (
    CrossDockLink,
    GoodsReceipt,
    GoodsReceiptLine,
    PurchaseOrder,
    PurchaseOrderLine,
    PutawayTask,
)
from app.modules.inventory.model import (
    BillOfMaterials,
    BOMComponent,
    CycleCount,
    CycleCountItem,
    ReplenishmentRule,
    ReplenishmentTask,
    StockBalance,
    StockLedger,
    StockTransportOrder,
    StockTransportOrderLine,
)
from app.modules.outbound.model import (
    BatchPickTask,
    BatchPickTaskLine,
    PickTask,
    PickTaskLine,
    ReturnOrder,
    ReturnOrderLine,
    SalesOrder,
    SalesOrderLine,
    Shipment,
    Wave,
    WaveOrderAssignment,
)
from app.modules.samples.model import (
    SampleLoan,
    SampleMaintenanceLog,
    SampleRecord,
)
from app.modules.warehouses.model import Location, Warehouse

metadata = Base.metadata

__all__ = [
    "AuditLog",
    "Base",
    "BatchPickTask",
    "BatchPickTaskLine",
    "BillOfMaterials",
    "BOMComponent",
    "Category",
    "CrossDockLink",
    "CycleCount",
    "CycleCountItem",
    "GoodsReceipt",
    "GoodsReceiptLine",
    "IdempotencyRecord",
    "Location",
    "Lot",
    "OutboxEvent",
    "Partner",
    "PickTask",
    "PickTaskLine",
    "Product",
    "PurchaseOrder",
    "PurchaseOrderLine",
    "PutawayTask",
    "RefreshToken",
    "ReplenishmentRule",
    "ReplenishmentTask",
    "ReturnOrder",
    "ReturnOrderLine",
    "SalesOrder",
    "SalesOrderLine",
    "SampleLoan",
    "SampleMaintenanceLog",
    "SampleRecord",
    "Shipment",
    "StockBalance",
    "StockLedger",
    "StockTransportOrder",
    "StockTransportOrderLine",
    "User",
    "Warehouse",
    "Wave",
    "WaveOrderAssignment",
    "metadata",
    "user_warehouses",
]
