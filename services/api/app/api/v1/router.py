from fastapi import APIRouter

from app.api.v1.routes import (
    alerts,
    assets,
    audit,
    dashboard,
    health,
    incidents,
    intelligence,
    live,
    machines,
    notifications,
    operations,
    predictions,
    sensors,
    simulations,
    simulator,
    sites,
    users,
    work_orders,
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
api_router.include_router(users.router)
api_router.include_router(alerts.router)
api_router.include_router(incidents.router)
api_router.include_router(work_orders.router)
api_router.include_router(notifications.router)
api_router.include_router(operations.router)
api_router.include_router(audit.router)
