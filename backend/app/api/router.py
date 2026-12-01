from fastapi import APIRouter

from app.modules.ai.router import router as ai_router
from app.modules.auth.router import router as auth_router
from app.modules.auth.router import users_router
from app.modules.catalog.router import router as catalog_router
from app.modules.inbound.router import router as inbound_router
from app.modules.inventory.router import router as inventory_router
from app.modules.outbound.router import router as outbound_router
from app.modules.samples.router import router as samples_router
from app.modules.warehouses.router import router as warehouses_router

api_router = APIRouter()

api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(warehouses_router)
api_router.include_router(catalog_router)
api_router.include_router(inventory_router)
api_router.include_router(inbound_router)
api_router.include_router(outbound_router)
api_router.include_router(samples_router)
api_router.include_router(ai_router)
