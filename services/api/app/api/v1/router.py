from fastapi import APIRouter

from app.api.v1.routes import assets, health, sensors, sites

api_router = APIRouter()
api_router.include_router(health.router, tags=["health"])
api_router.include_router(sites.router)
api_router.include_router(assets.router)
api_router.include_router(sensors.router)
