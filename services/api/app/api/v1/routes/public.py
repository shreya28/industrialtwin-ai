"""Public REST API for authorised external applications (milestone 11).

Authenticated with an API key (``X-API-Key: itw_...`` or ``Authorization: Bearer itw_...``),
never with a user session. Each endpoint needs a scope, and data is limited to the key's
organization and sites; records outside them answer 404. There are no administrative
endpoints here. Requests are rate limited per key and recorded in the request log.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request, status
from industrialtwin_common.messages import Metrics, TelemetryMessage
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from app.api.deps import SessionDep
from app.integrations.api_keys import KeyAccess, KeyAccessDep, Scope, require_scope
from app.integrations.config import message_id_for
from app.models import (
    Alert,
    AlertSeverity,
    AlertStatus,
    Asset,
    EnvironmentReading,
    Incident,
    IncidentStatus,
    MachineReading,
    MachineStateRecord,
    Sensor,
    WorkOrder,
    WorkOrderStatus,
)

router = APIRouter(prefix="/public", tags=["public api"])

MAX_BATCH = 500
_PUBLIC_NS = uuid.UUID("2b7c6f1e-0d3a-4f55-8e21-7a9c4b6d1e03")


MachinesKey = Annotated[KeyAccess, require_scope(Scope.MACHINES_READ)]
TelemetryReadKey = Annotated[KeyAccess, require_scope(Scope.TELEMETRY_READ)]
TelemetryWriteKey = Annotated[KeyAccess, require_scope(Scope.TELEMETRY_WRITE)]
AlertsKey = Annotated[KeyAccess, require_scope(Scope.ALERTS_READ)]
IncidentsKey = Annotated[KeyAccess, require_scope(Scope.INCIDENTS_READ)]
WorkOrdersKey = Annotated[KeyAccess, require_scope(Scope.WORK_ORDERS_READ)]
EnvironmentKey = Annotated[KeyAccess, require_scope(Scope.ENVIRONMENT_READ)]

Limit = Annotated[int, Query(ge=1, le=500)]


async def _asset(session: SessionDep, access: KeyAccess, asset_id: uuid.UUID) -> Asset:
    asset = await session.get(Asset, asset_id)
    if asset is None or asset.site_id not in access.sites:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Machine not found")
    return asset


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


# --- identity -----------------------------------------------------------------------------


@router.get("/me")
async def me(access: KeyAccessDep) -> dict[str, Any]:
    """The calling key: organization, scopes, sites and expiry."""
    key = access.key
    return {
        "key": {"name": key.name, "prefix": key.prefix, "expires_at": _iso(key.expires_at)},
        "organization": {"id": str(access.organization.id), "name": access.organization.name},
        "scopes": sorted(s.value for s in access.scopes),
        "sites": [{"id": str(s.id), "code": s.code, "name": s.name} for s in access.sites.values()],
    }


@router.get("/sites")
async def sites(access: KeyAccessDep) -> list[dict[str, Any]]:
    return [
        {"id": str(s.id), "code": s.code, "name": s.name, "archived": s.archived}
        for s in access.sites.values()
    ]


# --- machines and readings ----------------------------------------------------------------


def _machine(asset: Asset, state: MachineStateRecord | None, site_code: str) -> dict[str, Any]:
    return {
        "id": str(asset.id),
        "site_id": str(asset.site_id),
        "site_code": site_code,
        "tag": asset.tag,
        "name": asset.name,
        "type": asset.asset_type.value,
        "status": asset.status.value,
        "manufacturer": asset.manufacturer,
        "model": asset.model,
        "state": state.state.value if state else None,
        "state_since": _iso(state.state_since) if state else None,
        "last_reading_at": _iso(state.last_reading_at) if state else None,
    }


@router.get("/machines")
async def machines(
    session: SessionDep,
    access: MachinesKey,
    site_id: uuid.UUID | None = None,
    limit: Limit = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    scope = access.site_scope(site_id)
    rows = await session.execute(
        select(Asset, MachineStateRecord)
        .outerjoin(MachineStateRecord, MachineStateRecord.asset_id == Asset.id)
        .where(Asset.site_id.in_(scope))
        .order_by(Asset.tag)
        .limit(limit)
        .offset(offset)
    )
    items = [_machine(a, st, access.sites[a.site_id].code) for a, st in rows]
    return {"items": items, "limit": limit, "offset": offset}


@router.get("/machines/{machine_id}")
async def machine(
    session: SessionDep, access: MachinesKey, machine_id: uuid.UUID
) -> dict[str, Any]:
    asset = await _asset(session, access, machine_id)
    state = await session.get(MachineStateRecord, asset.id)
    sensors = await session.scalars(
        select(Sensor).where(Sensor.asset_id == asset.id).order_by(Sensor.tag)
    )
    out = _machine(asset, state, access.sites[asset.site_id].code)
    out["sensors"] = [
        {
            "tag": s.tag,
            "name": s.name,
            "type": s.sensor_type.value,
            "unit": s.unit,
            "active": s.is_active,
            "limits": {
                "warn_low": s.warn_low,
                "alarm_low": s.alarm_low,
                "warn_high": s.warn_high,
                "alarm_high": s.alarm_high,
            },
        }
        for s in sensors
    ]
    return out


@router.get("/machines/{machine_id}/readings")
async def readings(
    session: SessionDep,
    access: TelemetryReadKey,
    machine_id: uuid.UUID,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    limit: Annotated[int, Query(ge=1, le=5_000)] = 1_000,
) -> dict[str, Any]:
    """Stored readings, newest first. ``simulated`` marks readings from a simulator."""
    asset = await _asset(session, access, machine_id)
    until = until or datetime.now(UTC)
    since = since or until - timedelta(hours=1)
    if since >= until:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "since must be before until")
    rows = await session.scalars(
        select(MachineReading)
        .where(
            MachineReading.asset_id == asset.id,
            MachineReading.time >= since,
            MachineReading.time < until,
        )
        .order_by(MachineReading.time.desc())
        .limit(limit)
    )
    items = [
        {
            "time": r.time.isoformat(),
            "state": r.state.value,
            "simulated": r.sim_health is not None,
            "metrics": {name: getattr(r, name) for name in Metrics.model_fields},
        }
        for r in rows
    ]
    return {
        "machine_id": str(asset.id),
        "since": since.isoformat(),
        "until": until.isoformat(),
        "items": items,
    }


class ReadingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    machine_id: uuid.UUID
    timestamp: AwareDatetime
    metrics: dict[str, float | None]
    # Optional client id: the same id (or the same machine + timestamp) is stored once.
    message_id: uuid.UUID | None = None
    seq: int = Field(default=0, ge=0)


class TelemetryBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    readings: list[ReadingIn] = Field(min_length=1, max_length=MAX_BATCH)


@router.post("/telemetry", status_code=status.HTTP_202_ACCEPTED)
async def send_telemetry(
    request: Request, session: SessionDep, access: TelemetryWriteKey, body: TelemetryBatch
) -> dict[str, Any]:
    """Queue readings for ingestion. Each one is validated like MQTT telemetry (plausible
    values, no future timestamps) and stored once per machine and timestamp; duplicates are
    accepted here and discarded when written."""
    runtime = getattr(request.app.state, "telemetry", None)
    if runtime is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Ingestion is not running")
    asset_ids = {r.machine_id for r in body.readings}
    assets = {a.id: a for a in await session.scalars(select(Asset).where(Asset.id.in_(asset_ids)))}
    source = f"api_key:{access.key.id}"
    accepted = 0
    errors: list[dict[str, Any]] = []
    for index, item in enumerate(body.readings):
        asset = assets.get(item.machine_id)
        site = access.sites.get(asset.site_id) if asset else None
        if asset is None or site is None:
            errors.append({"index": index, "error": "machine not found"})
            continue
        if site.archived:
            errors.append({"index": index, "error": f"site {site.code} is archived"})
            continue
        try:
            message = TelemetryMessage(
                message_id=item.message_id or message_id_for(_PUBLIC_NS, asset.tag, item.timestamp),
                factory_id=site.code,
                machine_id=asset.tag,
                timestamp=item.timestamp,
                seq=item.seq,
                metrics=Metrics(**item.metrics),
            )
        except (ValidationError, TypeError) as exc:
            detail = (
                "; ".join(
                    f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:3]
                )
                if isinstance(exc, ValidationError)
                else "invalid metrics"
            )
            runtime.ingest.reject_invalid(source, f"api {asset.tag}", detail)
            errors.append({"index": index, "error": detail})
            continue
        outcome = await runtime.ingest.submit(
            message, source=source, organization_id=access.organization.id, site_id=asset.site_id
        )
        if outcome == "queued":
            accepted += 1
        else:
            errors.append({"index": index, "error": outcome.replace("_", " ")})
    return {"accepted": accepted, "rejected": len(errors), "errors": errors}


# --- alerts, incidents, work orders -------------------------------------------------------


@router.get("/alerts")
async def alerts(
    session: SessionDep,
    access: AlertsKey,
    site_id: uuid.UUID | None = None,
    status_: Annotated[AlertStatus | None, Query(alias="status")] = None,
    severity: AlertSeverity | None = None,
    since: AwareDatetime | None = None,
    limit: Limit = 100,
) -> dict[str, Any]:
    stmt = (
        select(Alert, Asset)
        .join(Asset, Asset.id == Alert.asset_id)
        .where(Asset.site_id.in_(access.site_scope(site_id)))
    )
    if status_ is not None:
        stmt = stmt.where(Alert.status == status_)
    if severity is not None:
        stmt = stmt.where(Alert.severity == severity)
    if since is not None:
        stmt = stmt.where(Alert.last_seen_at >= since)
    rows = await session.execute(stmt.order_by(Alert.last_seen_at.desc()).limit(limit))
    return {
        "items": [
            {
                "id": str(a.id),
                "machine_id": str(asset.id),
                "machine_tag": asset.tag,
                "site_id": str(asset.site_id),
                "rule": a.rule.value,
                "severity": a.severity.value,
                "status": a.status.value,
                "title": a.title,
                "simulated": a.simulated,
                "first_seen_at": a.first_seen_at.isoformat(),
                "last_seen_at": a.last_seen_at.isoformat(),
                "resolved_at": _iso(a.resolved_at),
                "incident_id": str(a.incident_id) if a.incident_id else None,
            }
            for a, asset in rows
        ]
    }


@router.get("/incidents")
async def incidents(
    session: SessionDep,
    access: IncidentsKey,
    site_id: uuid.UUID | None = None,
    status_: Annotated[IncidentStatus | None, Query(alias="status")] = None,
    since: AwareDatetime | None = None,
    limit: Limit = 100,
) -> dict[str, Any]:
    stmt = (
        select(Incident, Asset)
        .join(Asset, Asset.id == Incident.asset_id)
        .where(Asset.site_id.in_(access.site_scope(site_id)))
    )
    if status_ is not None:
        stmt = stmt.where(Incident.status == status_)
    if since is not None:
        stmt = stmt.where(Incident.updated_at >= since)
    rows = await session.execute(stmt.order_by(Incident.opened_at.desc()).limit(limit))
    return {
        "items": [
            {
                "id": str(i.id),
                "number": i.number,
                "machine_id": str(asset.id),
                "machine_tag": asset.tag,
                "site_id": str(asset.site_id),
                "title": i.title,
                "severity": i.severity.value,
                "status": i.status.value,
                "opened_at": i.opened_at.isoformat(),
                "resolved_at": _iso(i.resolved_at),
                "closed_at": _iso(i.closed_at),
                "updated_at": i.updated_at.isoformat(),
            }
            for i, asset in rows
        ]
    }


@router.get("/work-orders")
async def work_orders(
    session: SessionDep,
    access: WorkOrdersKey,
    site_id: uuid.UUID | None = None,
    status_: Annotated[WorkOrderStatus | None, Query(alias="status")] = None,
    since: AwareDatetime | None = None,
    limit: Limit = 100,
) -> dict[str, Any]:
    stmt = (
        select(WorkOrder, Asset)
        .join(Asset, Asset.id == WorkOrder.asset_id)
        .where(Asset.site_id.in_(access.site_scope(site_id)))
    )
    if status_ is not None:
        stmt = stmt.where(WorkOrder.status == status_)
    if since is not None:
        stmt = stmt.where(WorkOrder.updated_at >= since)
    rows = await session.execute(stmt.order_by(WorkOrder.updated_at.desc()).limit(limit))
    return {
        "items": [
            {
                "id": str(w.id),
                "number": w.number,
                "machine_id": str(asset.id),
                "machine_tag": asset.tag,
                "site_id": str(asset.site_id),
                "title": w.title,
                "priority": w.priority.value,
                "status": w.status.value,
                "source": w.source,
                "due_at": _iso(w.due_at),
                "scheduled_for": _iso(w.scheduled_for),
                "completed_at": _iso(w.completed_at),
                "updated_at": w.updated_at.isoformat(),
            }
            for w, asset in rows
        ]
    }


# --- environment --------------------------------------------------------------------------


@router.get("/environment")
async def environment(
    session: SessionDep,
    access: EnvironmentKey,
    site_id: uuid.UUID | None = None,
    since: AwareDatetime | None = None,
    limit: Limit = 100,
) -> dict[str, Any]:
    """Weather observations as returned by the configured provider (nothing estimated)."""
    stmt = select(EnvironmentReading).where(
        EnvironmentReading.site_id.in_(access.site_scope(site_id))
    )
    if since is not None:
        stmt = stmt.where(EnvironmentReading.observed_at >= since)
    rows = await session.scalars(stmt.order_by(EnvironmentReading.observed_at.desc()).limit(limit))
    return {"items": [environment_item(r) for r in rows]}


def environment_item(r: EnvironmentReading) -> dict[str, Any]:
    return {
        "site_id": str(r.site_id),
        "provider": r.provider,
        "observed_at": r.observed_at.isoformat(),
        "fetched_at": r.fetched_at.isoformat(),
        "latitude": r.latitude,
        "longitude": r.longitude,
        "temperature_c": r.temperature_c,
        "relative_humidity_pct": r.relative_humidity_pct,
        "pressure_hpa": r.pressure_hpa,
        "wind_speed_ms": r.wind_speed_ms,
        "precipitation_mm": r.precipitation_mm,
    }
