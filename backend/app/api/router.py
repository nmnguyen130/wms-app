from fastapi import APIRouter

from app.api.health import health_router
from app.modules.ai.router import router as ai_router
from app.modules.audit.router import router as audit_router
from app.modules.auth.router import router as auth_router
from app.modules.catalog.router import router as catalog_router
from app.modules.inbound.router import router as inbound_router
from app.modules.inventory.router import router as inventory_router
from app.modules.locations.router import router as locations_router
from app.modules.maintenance.router import router as maintenance_router
from app.modules.outbound.router import router as outbound_router
from app.modules.partners.router import router as partners_router
from app.modules.reports.router import router as reports_router
from app.modules.returns.router import router as returns_router
from app.modules.warehouses.router import router as warehouses_router
from app.modules.work.router import router as work_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(warehouses_router)
api_router.include_router(audit_router)
api_router.include_router(catalog_router)
api_router.include_router(partners_router)
api_router.include_router(locations_router)
api_router.include_router(inventory_router)
api_router.include_router(work_router)
api_router.include_router(inbound_router)
api_router.include_router(outbound_router)
api_router.include_router(returns_router)
api_router.include_router(maintenance_router)
api_router.include_router(reports_router)
api_router.include_router(ai_router)
