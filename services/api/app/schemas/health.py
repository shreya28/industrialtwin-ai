from typing import Literal

from pydantic import BaseModel

DependencyState = Literal["ok", "unavailable", "disabled"]


class DependencyStatus(BaseModel):
    name: str
    status: DependencyState
    latency_ms: float | None = None
    detail: str | None = None


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    service: str
    version: str
    environment: str
    dependencies: list[DependencyStatus]
