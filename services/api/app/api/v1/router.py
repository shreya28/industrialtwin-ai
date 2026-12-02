from fastapi import APIRouter

from app.api.v1.routes import (
    assets,
    dashboard,
    health,
    intelligence,
    live,
    machines,
    predictions,
    sensors,
    simulations,
    simulator,
    sites,
)

api_router = APIRouter()
api_router.include_router(health.router, tags=["health"])
api_router.include_router(sites.router)
api_router.include_router(assets.router)
api_router.include_router(sensors.router)
api_router.include_router(machines.router)
api_router.include_router(predictions.router)
api_router.include_router(intelligence.router)
api_router.include_router(dashboard.router)
api_router.include_router(simulator.router)
api_router.include_router(simulations.router)
api_router.include_router(live.router)
