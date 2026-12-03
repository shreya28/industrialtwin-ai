from fastapi import APIRouter, Depends

from app.api.access import current_access
from app.api.v1.routes import (
    alerts,
    analytics,
    assets,
    audit,
    auth,
    copilot,
    dashboard,
    fleet,
    health,
    incidents,
    integrations,
    intelligence,
    live,
    machines,
    notifications,
    operations,
    organization,
    predictions,
    public,
    sensors,
    simulations,
    simulator,
    sites,
    users,
    work_orders,
)

api_router = APIRouter()
# Public: health checks, signing in and accepting an invitation.
api_router.include_router(health.router, tags=["health"])
api_router.include_router(auth.router)
# The WebSocket authenticates itself (HTTP dependencies cannot answer a handshake).
api_router.include_router(live.router)
# Milestone 11: the public API authenticates with API keys, never with user sessions.
api_router.include_router(public.router)

# Everything else requires a signed-in user (milestone 8). Routes then check permissions
# and limit data to the caller's sites.
protected = APIRouter(dependencies=[Depends(current_access)])
for module in (
    organization,
    sites,
    fleet,
    assets,
    sensors,
    machines,
    predictions,
    intelligence,
    dashboard,
    simulator,
    simulations,
    users,
    alerts,
    incidents,
    work_orders,
    notifications,
    operations,
    audit,
    analytics,
    copilot,
    integrations,
):
    protected.include_router(module.router)
api_router.include_router(protected)
