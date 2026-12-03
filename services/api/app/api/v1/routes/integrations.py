"""Integration management (milestone 11): connectors, health, API keys, webhooks and CSV.

Permissions
* ``integrations.manage`` (organization admins): create, change, test, retry and delete
  integrations; manage API keys and webhooks.
* ``integrations.view`` (site managers): see integrations and their health for their own
  sites.
* CSV import needs ``machines.configure`` on every site in the file; exports cover the sites
  the caller can see.

Nothing secret is ever returned: integrations show the *name* of their credential variable
and whether it is set; API keys and webhook secrets are shown once, when created or rotated.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import AwareDatetime, ValidationError
from sqlalchemy import case, func, select

from app.analytics.export import to_csv
from app.api.access import Access, AccessDep
from app.api.deps import SessionDep, commit
from app.auth.permissions import Permission
from app.core.config import get_settings
from app.integrations import csv_io, webhooks
from app.integrations.api_keys import SCOPE_HELP, Scope, generate_key
from app.integrations.config import CONFIG_MODELS, SECRET_NEEDS, config_errors, parse_config
from app.integrations.connectors import Connector
from app.integrations.manager import IntegrationManager
from app.integrations.secrets import (
    SECRET_ENV_PATTERN,
    ca_file_problem,
    org_secret_prefix,
    secret_configured,
    secret_env_problem,
    webhook_secret,
    webhooks_available,
)
from app.models import (
    ApiKey,
    ApiRequest,
    Integration,
    IntegrationEvent,
    IntegrationKind,
    IntegrationStatus,
    Site,
    WebhookDelivery,
    WebhookDeliveryStatus,
    WebhookEndpoint,
)
from app.operations.audit import audit
from app.schemas.integrations import (
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyOut,
    ApiRequestOut,
    CsvIn,
    DeliveryOut,
    IntegrationCreate,
    IntegrationEventOut,
    IntegrationOut,
    IntegrationUpdate,
    TestOut,
    WebhookCreate,
    WebhookCreated,
    WebhookOut,
    WebhookUpdate,
)
from app.telemetry.ingest import BUILTIN_SOURCE
from app.telemetry.runtime import TelemetryRuntime

router = APIRouter(prefix="/integrations", tags=["integrations"])
# Routes under /integrations/{integration_id}; added last so fixed paths match first.
item_router = APIRouter()

CONFLICT = "An integration with this name already exists"
IN_USE = "Referenced record does not exist"


# --- helpers ------------------------------------------------------------------------------


def _runtime(request: Request) -> TelemetryRuntime | None:
    return getattr(request.app.state, "telemetry", None)


def _manager(request: Request) -> IntegrationManager | None:
    runtime = _runtime(request)
    return runtime.integrations if runtime is not None else None


def _manage(access: Access) -> None:
    access.require(Permission.INTEGRATIONS_MANAGE)


def _view_sites(access: Access) -> frozenset[uuid.UUID] | None:
    """Sites whose integrations the caller may see; None = the whole organization."""
    if access.can(Permission.INTEGRATIONS_MANAGE):
        return None
    sites = frozenset(s for s in access.site_ids if access.can(Permission.INTEGRATIONS_VIEW, s))
    if not sites:
        access.require(Permission.INTEGRATIONS_VIEW)  # 403 with the standard message
    return sites


def _live(request: Request, integration_id: uuid.UUID) -> Connector | None:
    manager = _manager(request)
    running = manager.running.get(integration_id) if manager else None
    return running.connector if running else None


def _out(
    request: Request, integration: Integration, site_code: str | None, org_slug: str
) -> IntegrationOut:
    # A disabled integration's connector stops at the next sync; report it as disabled now.
    connector = _live(request, integration.id) if integration.enabled else None
    status_, detail = integration.status, integration.status_detail
    counters = integration.counters or {}
    last_success, last_error_at, last_error = (
        integration.last_success_at,
        integration.last_error_at,
        integration.last_error,
    )
    if connector is not None:  # fresher than the last persisted snapshot
        status_, detail = connector.status()
        manager = _manager(request)
        counters = manager.counters(connector) if manager else counters
        last_success = connector.last_success_at or last_success
        if connector.last_error_at is not None:
            last_error_at, last_error = connector.last_error_at, connector.last_error
    return IntegrationOut(
        id=integration.id,
        kind=integration.kind,
        name=integration.name,
        site_id=integration.site_id,
        site_code=site_code,
        enabled=integration.enabled,
        config=integration.config,
        secret_env=integration.secret_env,
        secret_configured=secret_configured(integration.secret_env, org_slug),
        status=status_,
        status_detail=detail,
        simulated=integration.kind is IntegrationKind.SIMULATED,
        last_attempt_at=connector.last_attempt_at if connector else integration.last_attempt_at,
        last_success_at=last_success,
        last_error_at=last_error_at,
        last_error=last_error,
        counters=counters,
        running=connector is not None,
        created_at=integration.created_at,
        updated_at=integration.updated_at,
    )


async def _integration(
    session: SessionDep, access: Access, integration_id: uuid.UUID, *, manage: bool
) -> tuple[Integration, str | None]:
    row = (
        await session.execute(
            select(Integration, Site.code)
            .outerjoin(Site, Site.id == Integration.site_id)
            .where(
                Integration.id == integration_id,
                Integration.organization_id == access.organization.id,
            )
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Integration not found")
    integration, code = row
    sites = None if manage else _view_sites(access)
    if manage:
        _manage(access)
    elif sites is not None and integration.site_id not in sites:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Integration not found")
    return integration, code


def _validate(
    kind: IntegrationKind, config: dict[str, Any], secret_env: str | None, org_slug: str
) -> dict[str, Any]:
    if secret_env:
        problem = secret_env_problem(secret_env, org_slug)
        if problem is not None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    try:
        parsed = parse_config(kind, config)
    except ValidationError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {"message": "Invalid configuration", "errors": config_errors(exc)},
        ) from None
    if SECRET_NEEDS[kind] == "none" and secret_env:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"{kind.value} integrations take no secret"
        )
    data = parsed.model_dump(mode="json", exclude_none=True)
    ca_problem = ca_file_problem(data.get("tls_ca_file"))
    if ca_problem is not None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, ca_problem)
    if (
        kind is IntegrationKind.WEATHER
        and data.get("provider") == "openweathermap"
        and not secret_env
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "OpenWeatherMap needs secret_env naming the variable that holds the API key",
        )
    if (
        kind in (IntegrationKind.MQTT, IntegrationKind.OPCUA)
        and data.get("username")
        and not secret_env
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "A username needs secret_env naming the variable that holds the password",
        )
    return data


def _check_site(access: Access, site_id: uuid.UUID) -> None:
    site = access.sites.get(site_id)
    if site is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "site_id does not exist")
    access.require_writable(site_id)


def _wake(request: Request) -> None:
    manager = _manager(request)
    if manager is not None:
        manager.request_sync()


# --- catalogue ----------------------------------------------------------------------------


@router.get("/catalog")
async def catalog(access: AccessDep) -> dict[str, Any]:
    """What can be configured: kinds and their settings, API scopes and webhook events."""
    _view_sites(access)
    settings = get_settings()
    return {
        "kinds": [
            {
                "kind": kind.value,
                "secret": SECRET_NEEDS[kind],
                "schema": model.model_json_schema(),
                "simulated": kind is IntegrationKind.SIMULATED,
            }
            for kind, model in CONFIG_MODELS.items()
        ],
        "secret_env_pattern": SECRET_ENV_PATTERN.pattern,
        # Variables this organization may name (the platform organization may use any).
        "secret_env_prefix": org_secret_prefix(access.organization.slug),
        "scopes": [{"scope": s.value, "description": SCOPE_HELP[s]} for s in Scope],
        "webhook_events": [
            {"event": name, "description": text} for name, text in webhooks.EVENT_TYPES.items()
        ],
        "webhooks_available": webhooks_available(),
        "integrations_running": settings.integrations_enabled,
        "api_key_requests_per_minute": settings.api_key_requests_per_minute,
    }


# --- integrations -------------------------------------------------------------------------


@router.get("", response_model=list[IntegrationOut])
async def list_integrations(
    request: Request, session: SessionDep, access: AccessDep
) -> list[IntegrationOut]:
    sites = _view_sites(access)
    stmt = (
        select(Integration, Site.code)
        .outerjoin(Site, Site.id == Integration.site_id)
        .where(Integration.organization_id == access.organization.id)
        .order_by(Integration.name)
    )
    if sites is not None:
        stmt = stmt.where(Integration.site_id.in_(sites))
    return [
        _out(request, i, code, access.organization.slug) for i, code in await session.execute(stmt)
    ]


@router.post("", response_model=IntegrationOut, status_code=status.HTTP_201_CREATED)
async def create_integration(
    body: IntegrationCreate, request: Request, session: SessionDep, access: AccessDep
) -> IntegrationOut:
    _manage(access)
    _check_site(access, body.site_id)
    config = _validate(body.kind, body.config, body.secret_env, access.organization.slug)
    integration = Integration(
        id=uuid.uuid4(),
        organization_id=access.organization.id,
        site_id=body.site_id,
        kind=body.kind,
        name=body.name,
        enabled=body.enabled,
        config=config,
        secret_env=body.secret_env,
        status=IntegrationStatus.CONNECTING if body.enabled else IntegrationStatus.DISABLED,
        created_by_id=access.user.id,
    )
    session.add(integration)
    audit(
        session,
        action="integration.created",
        entity_type="integration",
        entity_id=integration.id,
        actor_id=access.user.id,
        site_id=body.site_id,
        organization_id=access.organization.id,
        kind=body.kind,
        name=body.name,
        enabled=body.enabled,
        secret_env=body.secret_env,
    )
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(integration)
    _wake(request)
    return _out(request, integration, access.sites[body.site_id].code, access.organization.slug)


@router.get("/health")
async def health(request: Request, session: SessionDep, access: AccessDep) -> dict[str, Any]:
    """Status, last sync, errors and volume for every integration the caller may see, plus
    the built-in MQTT ingest, webhooks and API keys (organization admins)."""
    sites = _view_sites(access)
    integrations = await list_integrations(request, session, access)
    by_status: dict[str, int] = {}
    for i in integrations:
        by_status[i.status.value] = by_status.get(i.status.value, 0) + 1
    out: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "integrations": [i.model_dump(mode="json") for i in integrations],
        "by_status": by_status,
        "needs_attention": [
            {
                "id": str(i.id),
                "name": i.name,
                "status": i.status.value,
                "detail": i.status_detail or i.last_error,
            }
            for i in integrations
            if i.enabled and i.status in (IntegrationStatus.ERROR, IntegrationStatus.DEGRADED)
        ],
    }
    if sites is not None:
        return out  # site managers see their sites' integrations only

    runtime = _runtime(request)
    settings = get_settings()
    if runtime is not None and access.is_platform_org:
        # The built-in MQTT path is shared by the deployment: shown to its platform admins.
        builtin = runtime.ingest.sources.get(BUILTIN_SOURCE)
        out["builtin_mqtt"] = {
            "enabled": runtime.mqtt is not None,
            "connected": bool(runtime.mqtt and runtime.mqtt.connected),
            "last_error": runtime.mqtt.last_error if runtime.mqtt else None,
            "counters": builtin.as_dict() if builtin else {},
            "queue_depth": runtime.ingest.queue.qsize(),
            "dropped_write_failed": runtime.ingest.stats.dropped_write_failed,
        }
    now = datetime.now(UTC)
    day = now - timedelta(hours=24)
    endpoint_ids = select(WebhookEndpoint.id).where(
        WebhookEndpoint.organization_id == access.organization.id
    )
    wh = (
        await session.execute(
            select(
                func.count().filter(WebhookDelivery.status == WebhookDeliveryStatus.PENDING),
                func.count().filter(WebhookDelivery.status == WebhookDeliveryStatus.FAILED),
                func.count().filter(
                    WebhookDelivery.status == WebhookDeliveryStatus.DELIVERED,
                    WebhookDelivery.delivered_at >= day,
                ),
            ).where(WebhookDelivery.endpoint_id.in_(endpoint_ids))
        )
    ).one()
    endpoints = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(WebhookEndpoint.enabled.is_(True)),
            ).where(WebhookEndpoint.organization_id == access.organization.id)
        )
    ).one()
    out["webhooks"] = {
        "available": webhooks_available(),
        "endpoints": endpoints[0],
        "enabled": endpoints[1],
        "pending": wh[0],
        "failed": wh[1],
        "delivered_24h": wh[2],
        "job_last_run_at": (
            runtime.webhooks.last_run_at.isoformat()
            if runtime is not None and runtime.webhooks and runtime.webhooks.last_run_at
            else None
        ),
    }
    key_ids = select(ApiKey.id).where(ApiKey.organization_id == access.organization.id)
    keys = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(
                    ApiKey.revoked_at.is_(None),
                    (ApiKey.expires_at.is_(None)) | (ApiKey.expires_at > now),
                ),
            ).where(ApiKey.organization_id == access.organization.id)
        )
    ).one()
    reqs = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(ApiRequest.status_code == 429),
                func.count().filter(ApiRequest.status_code >= 500),
            ).where(ApiRequest.api_key_id.in_(key_ids), ApiRequest.at >= now - timedelta(hours=1))
        )
    ).one()
    out["api_keys"] = {
        "total": keys[0],
        "active": keys[1],
        "requests_1h": reqs[0],
        "rate_limited_1h": reqs[1],
        "server_errors_1h": reqs[2],
        "requests_per_minute_default": settings.api_key_requests_per_minute,
    }
    out["integrations_running"] = settings.integrations_enabled and _manager(request) is not None
    return out


def _prom_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


@router.get("/metrics", response_class=Response)
async def metrics(request: Request, session: SessionDep, access: AccessDep) -> Response:
    """Prometheus text format: per-integration status and ingest counters."""
    _manage(access)
    integrations = await list_integrations(request, session, access)
    lines = [
        "# HELP itw_integration_up 1 when the integration is connected or degraded.",
        "# TYPE itw_integration_up gauge",
    ]
    for i in integrations:
        up = 1 if i.status in (IntegrationStatus.CONNECTED, IntegrationStatus.DEGRADED) else 0
        lines.append(
            f'itw_integration_up{{name="{_prom_label(i.name)}",kind="{i.kind.value}"}} {up}'
        )
    lines += [
        "# HELP itw_integration_readings_total Readings by outcome since the connector started.",
        "# TYPE itw_integration_readings_total counter",
    ]
    for i in integrations:
        ingest = i.counters.get("ingest", {}) if isinstance(i.counters, dict) else {}
        for outcome in (
            "received",
            "stored",
            "duplicates",
            "rejected_invalid",
            "rejected_unknown_machine",
            "dropped",
        ):
            value = ingest.get(outcome, 0)
            labels = f'name="{_prom_label(i.name)}",outcome="{outcome}"'
            lines.append(f"itw_integration_readings_total{{{labels}}} {value}")
    return Response("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")


@item_router.get("/{integration_id}", response_model=IntegrationOut)
async def get_integration(
    integration_id: uuid.UUID, request: Request, session: SessionDep, access: AccessDep
) -> IntegrationOut:
    integration, code = await _integration(session, access, integration_id, manage=False)
    return _out(request, integration, code, access.organization.slug)


@item_router.patch("/{integration_id}", response_model=IntegrationOut)
async def update_integration(
    integration_id: uuid.UUID,
    body: IntegrationUpdate,
    request: Request,
    session: SessionDep,
    access: AccessDep,
) -> IntegrationOut:
    integration, code = await _integration(session, access, integration_id, manage=True)
    changes: dict[str, Any] = {}
    sent = body.model_fields_set
    if "site_id" in sent and body.site_id is not None and body.site_id != integration.site_id:
        _check_site(access, body.site_id)
        changes["site_id"] = (integration.site_id, body.site_id)
        integration.site_id = body.site_id
        code = access.sites[body.site_id].code
    if "name" in sent and body.name is not None and body.name != integration.name:
        changes["name"] = (integration.name, body.name)
        integration.name = body.name
    secret_env = body.secret_env if "secret_env" in sent else integration.secret_env
    config = body.config if body.config is not None else integration.config
    if "config" in sent or "secret_env" in sent:
        new_config = _validate(integration.kind, config, secret_env, access.organization.slug)
        if new_config != integration.config:
            changed_keys = sorted(
                k
                for k in set(new_config) | set(integration.config)
                if new_config.get(k) != integration.config.get(k)
            )
            changes["config_keys"] = changed_keys
            integration.config = new_config
        if secret_env != integration.secret_env:
            changes["secret_env"] = (integration.secret_env, secret_env)
            integration.secret_env = secret_env
    if "enabled" in sent and body.enabled is not None and body.enabled != integration.enabled:
        changes["enabled"] = (integration.enabled, body.enabled)
        integration.enabled = body.enabled
        if not body.enabled:
            integration.status = IntegrationStatus.DISABLED
            integration.status_detail = "Disabled"
    if changes:
        audit(
            session,
            action="integration.updated",
            entity_type="integration",
            entity_id=integration.id,
            actor_id=access.user.id,
            site_id=integration.site_id,
            organization_id=access.organization.id,
            fields=changes,
        )
        await commit(session, conflict=CONFLICT, in_use=IN_USE)
        await session.refresh(integration)
        _wake(request)
    return _out(request, integration, code, access.organization.slug)


@item_router.delete("/{integration_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_integration(
    integration_id: uuid.UUID, request: Request, session: SessionDep, access: AccessDep
) -> Response:
    """Removes the configuration and its event log. Readings and weather observations it
    already stored are kept."""
    integration, _ = await _integration(session, access, integration_id, manage=True)
    audit(
        session,
        action="integration.deleted",
        entity_type="integration",
        entity_id=integration.id,
        actor_id=access.user.id,
        site_id=integration.site_id,
        organization_id=access.organization.id,
        kind=integration.kind,
        name=integration.name,
    )
    await session.delete(integration)
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    _wake(request)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@item_router.post("/{integration_id}/test", response_model=TestOut)
async def test_integration(
    integration_id: uuid.UUID, request: Request, session: SessionDep, access: AccessDep
) -> TestOut:
    """Connect once (or fetch once) and report; stores no readings. External systems are
    contacted only here and by enabled integrations."""
    integration, code = await _integration(session, access, integration_id, manage=True)
    runtime = _runtime(request)
    if runtime is None or code is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Integration runtime is not available"
        )
    manager = runtime.integrations or IntegrationManager(runtime.ingest, runtime.registry)
    result = await manager.test(integration, code, access.organization.slug)
    session.add(
        IntegrationEvent(
            id=uuid.uuid4(),
            integration_id=integration.id,
            level="info" if result.ok else "warning",
            kind="test",
            message=("Test passed: " if result.ok else "Test failed: ") + result.message[:900],
            detail={"by": str(access.user.id)},
        )
    )
    await session.commit()
    return TestOut(
        ok=result.ok,
        message=result.message,
        detail=result.detail,
        simulated=integration.kind is IntegrationKind.SIMULATED,
    )


@item_router.post("/{integration_id}/retry", response_model=IntegrationOut)
async def retry_integration(
    integration_id: uuid.UUID, request: Request, session: SessionDep, access: AccessDep
) -> IntegrationOut:
    """Reconnect now instead of waiting for the backoff (enabled integrations only)."""
    integration, code = await _integration(session, access, integration_id, manage=True)
    if not integration.enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Enable the integration first")
    manager = _manager(request)
    if manager is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Integrations are not running in this process"
        )
    await manager.restart(integration.id)
    session.add(
        IntegrationEvent(
            id=uuid.uuid4(),
            integration_id=integration.id,
            level="info",
            kind="retry",
            message="Reconnect requested",
            detail={"by": str(access.user.id)},
        )
    )
    await session.commit()
    await manager.sync()
    await session.refresh(integration)
    return _out(request, integration, code, access.organization.slug)


@item_router.get("/{integration_id}/events", response_model=list[IntegrationEventOut])
async def integration_events(
    integration_id: uuid.UUID,
    session: SessionDep,
    access: AccessDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[IntegrationEvent]:
    integration, _ = await _integration(session, access, integration_id, manage=False)
    rows = await session.scalars(
        select(IntegrationEvent)
        .where(IntegrationEvent.integration_id == integration.id)
        .order_by(IntegrationEvent.at.desc())
        .limit(limit)
    )
    return list(rows)


# --- API keys -----------------------------------------------------------------------------


def _key_out(key: ApiKey, requests_24h: int) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {
        "id": key.id,
        "name": key.name,
        "prefix": key.prefix,
        "scopes": key.scopes,
        "all_sites": key.all_sites,
        "site_ids": [uuid.UUID(s) for s in key.site_ids],
        "rate_limit_per_minute": min(
            key.rate_limit_per_minute or get_settings().api_key_requests_per_minute,
            get_settings().api_key_requests_per_minute,
        ),
        "created_at": key.created_at,
        "expires_at": key.expires_at,
        "revoked_at": key.revoked_at,
        "last_used_at": key.last_used_at,
        "active": key.revoked_at is None and (key.expires_at is None or key.expires_at > now),
        "requests_24h": requests_24h,
    }


@router.get("/api-keys", response_model=list[ApiKeyOut])
async def list_api_keys(session: SessionDep, access: AccessDep) -> list[dict[str, Any]]:
    _manage(access)
    day = datetime.now(UTC) - timedelta(hours=24)
    counts = (
        select(ApiRequest.api_key_id, func.count().label("n"))
        .where(ApiRequest.at >= day)
        .group_by(ApiRequest.api_key_id)
        .subquery()
    )
    rows = await session.execute(
        select(ApiKey, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.api_key_id == ApiKey.id)
        .where(ApiKey.organization_id == access.organization.id)
        .order_by(case((ApiKey.revoked_at.is_(None), 0), else_=1), ApiKey.created_at.desc())
    )
    return [_key_out(k, n) for k, n in rows]


@router.post("/api-keys", response_model=ApiKeyCreated, status_code=status.HTTP_201_CREATED)
async def create_api_key(
    body: ApiKeyCreate, session: SessionDep, access: AccessDep
) -> dict[str, Any]:
    _manage(access)
    if not body.all_sites and not body.site_ids:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose sites or all_sites for the key"
        )
    for site_id in body.site_ids:
        if site_id not in access.sites:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "site_ids contains an unknown site"
            )
    if body.expires_at is not None and body.expires_at <= datetime.now(UTC):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "expires_at must be in the future"
        )
    full, prefix, hashed = generate_key()
    key = ApiKey(
        id=uuid.uuid4(),
        organization_id=access.organization.id,
        name=body.name,
        prefix=prefix,
        key_hash=hashed,
        scopes=sorted({s.value for s in body.scopes}),
        all_sites=body.all_sites,
        site_ids=[] if body.all_sites else sorted({str(s) for s in body.site_ids}),
        rate_limit_per_minute=body.rate_limit_per_minute,
        created_by_id=access.user.id,
        expires_at=body.expires_at,
    )
    session.add(key)
    audit(
        session,
        action="api_key.created",
        entity_type="api_key",
        entity_id=key.id,
        actor_id=access.user.id,
        organization_id=access.organization.id,
        name=key.name,
        prefix=prefix,
        scopes=key.scopes,
        all_sites=key.all_sites,
        site_ids=key.site_ids,
        expires_at=body.expires_at,
    )
    await commit(session, conflict="Key collision; try again", in_use=IN_USE)
    await session.refresh(key)
    return {**_key_out(key, 0), "key": full}


async def _api_key(session: SessionDep, access: Access, key_id: uuid.UUID) -> ApiKey:
    _manage(access)
    key = await session.get(ApiKey, key_id)
    if key is None or key.organization_id != access.organization.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "API key not found")
    return key


@router.post("/api-keys/{key_id}/revoke", response_model=ApiKeyOut)
async def revoke_api_key(
    key_id: uuid.UUID, session: SessionDep, access: AccessDep
) -> dict[str, Any]:
    key = await _api_key(session, access, key_id)
    if key.revoked_at is None:
        key.revoked_at = datetime.now(UTC)
        key.revoked_by_id = access.user.id
        audit(
            session,
            action="api_key.revoked",
            entity_type="api_key",
            entity_id=key.id,
            actor_id=access.user.id,
            organization_id=access.organization.id,
            prefix=key.prefix,
        )
        await session.commit()
        await session.refresh(key)
    return _key_out(key, 0)


@router.get("/api-keys/{key_id}/requests", response_model=list[ApiRequestOut])
async def api_key_requests(
    key_id: uuid.UUID,
    session: SessionDep,
    access: AccessDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[ApiRequest]:
    key = await _api_key(session, access, key_id)
    rows = await session.scalars(
        select(ApiRequest)
        .where(ApiRequest.api_key_id == key.id)
        .order_by(ApiRequest.at.desc())
        .limit(limit)
    )
    return list(rows)


# --- webhooks -----------------------------------------------------------------------------


def _need_webhooks() -> None:
    if not webhooks_available():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Webhooks need INTEGRATIONS_SECRET_KEY (at least 32 characters) on the API",
        )


async def _check_url(url: str) -> None:
    try:
        await webhooks.check_target(url)
    except webhooks.TargetError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"url: {exc}") from None


async def _webhook_out(session: SessionDep, endpoint: WebhookEndpoint) -> dict[str, Any]:
    day = datetime.now(UTC) - timedelta(hours=24)
    pending, failed, delivered = (
        await session.execute(
            select(
                func.count().filter(WebhookDelivery.status == WebhookDeliveryStatus.PENDING),
                func.count().filter(WebhookDelivery.status == WebhookDeliveryStatus.FAILED),
                func.count().filter(
                    WebhookDelivery.status == WebhookDeliveryStatus.DELIVERED,
                    WebhookDelivery.delivered_at >= day,
                ),
            ).where(WebhookDelivery.endpoint_id == endpoint.id)
        )
    ).one()
    return {
        "id": endpoint.id,
        "name": endpoint.name,
        "url": endpoint.url,
        "events": endpoint.events,
        "site_ids": [uuid.UUID(s) for s in endpoint.site_ids]
        if endpoint.site_ids is not None
        else None,
        "enabled": endpoint.enabled,
        "disabled_reason": endpoint.disabled_reason,
        "secret_version": endpoint.secret_version,
        "consecutive_failures": endpoint.consecutive_failures,
        "last_success_at": endpoint.last_success_at,
        "last_failure_at": endpoint.last_failure_at,
        "pending": pending,
        "failed": failed,
        "delivered_24h": delivered,
        "created_at": endpoint.created_at,
    }


async def _endpoint(session: SessionDep, access: Access, endpoint_id: uuid.UUID) -> WebhookEndpoint:
    _manage(access)
    endpoint = await session.get(WebhookEndpoint, endpoint_id)
    if endpoint is None or endpoint.organization_id != access.organization.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Webhook not found")
    return endpoint


def _site_list(access: Access, site_ids: list[uuid.UUID] | None) -> list[str] | None:
    if site_ids is None:
        return None
    for site_id in site_ids:
        if site_id not in access.sites:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "site_ids contains an unknown site"
            )
    return sorted({str(s) for s in site_ids})


@router.get("/webhooks", response_model=list[WebhookOut])
async def list_webhooks(session: SessionDep, access: AccessDep) -> list[dict[str, Any]]:
    _manage(access)
    endpoints = await session.scalars(
        select(WebhookEndpoint)
        .where(WebhookEndpoint.organization_id == access.organization.id)
        .order_by(WebhookEndpoint.name)
    )
    return [await _webhook_out(session, e) for e in endpoints]


@router.post("/webhooks", response_model=WebhookCreated, status_code=status.HTTP_201_CREATED)
async def create_webhook(
    body: WebhookCreate, session: SessionDep, access: AccessDep
) -> dict[str, Any]:
    _manage(access)
    _need_webhooks()
    await _check_url(body.url)
    endpoint = WebhookEndpoint(
        id=uuid.uuid4(),
        organization_id=access.organization.id,
        name=body.name,
        url=body.url,
        events=sorted(set(body.events)),
        site_ids=_site_list(access, body.site_ids),
        enabled=body.enabled,
        secret_version=1,
        cursor_at=datetime.now(UTC),
        created_by_id=access.user.id,
    )
    session.add(endpoint)
    audit(
        session,
        action="webhook.created",
        entity_type="webhook",
        entity_id=endpoint.id,
        actor_id=access.user.id,
        organization_id=access.organization.id,
        name=body.name,
        url=body.url,
        events=endpoint.events,
        site_ids=endpoint.site_ids,
    )
    await commit(session, conflict="Webhook already exists", in_use=IN_USE)
    await session.refresh(endpoint)
    return {
        **(await _webhook_out(session, endpoint)),
        "secret": webhook_secret(endpoint.id, endpoint.secret_version),
    }


@router.patch("/webhooks/{endpoint_id}", response_model=WebhookOut)
async def update_webhook(
    endpoint_id: uuid.UUID, body: WebhookUpdate, session: SessionDep, access: AccessDep
) -> dict[str, Any]:
    endpoint = await _endpoint(session, access, endpoint_id)
    changes: dict[str, Any] = {}
    if body.url is not None and body.url != endpoint.url:
        await _check_url(body.url)
        changes["url"] = (endpoint.url, body.url)
        endpoint.url = body.url
    if body.name is not None and body.name != endpoint.name:
        changes["name"] = (endpoint.name, body.name)
        endpoint.name = body.name
    if body.events is not None:
        events: list[str] = sorted(set(body.events))
        if events != endpoint.events:
            changes["events"] = (endpoint.events, events)
            endpoint.events = events
    if body.all_sites:
        if endpoint.site_ids is not None:
            changes["site_ids"] = (endpoint.site_ids, None)
            endpoint.site_ids = None
    elif body.site_ids is not None:
        site_ids = _site_list(access, body.site_ids)
        if site_ids != endpoint.site_ids:
            changes["site_ids"] = (endpoint.site_ids, site_ids)
            endpoint.site_ids = site_ids
    if body.enabled is not None and body.enabled != endpoint.enabled:
        changes["enabled"] = (endpoint.enabled, body.enabled)
        endpoint.enabled = body.enabled
        if body.enabled:
            # Start fresh: no backlog from the time it was off, no inherited failure count.
            endpoint.disabled_reason = None
            endpoint.consecutive_failures = 0
            endpoint.cursor_at = datetime.now(UTC)
    if changes:
        audit(
            session,
            action="webhook.updated",
            entity_type="webhook",
            entity_id=endpoint.id,
            actor_id=access.user.id,
            organization_id=access.organization.id,
            fields=changes,
        )
        await session.commit()
        await session.refresh(endpoint)
    return await _webhook_out(session, endpoint)


@router.delete("/webhooks/{endpoint_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_webhook(
    endpoint_id: uuid.UUID, session: SessionDep, access: AccessDep
) -> Response:
    endpoint = await _endpoint(session, access, endpoint_id)
    audit(
        session,
        action="webhook.deleted",
        entity_type="webhook",
        entity_id=endpoint.id,
        actor_id=access.user.id,
        organization_id=access.organization.id,
        name=endpoint.name,
        url=endpoint.url,
    )
    await session.delete(endpoint)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/webhooks/{endpoint_id}/rotate-secret", response_model=WebhookCreated)
async def rotate_webhook_secret(
    endpoint_id: uuid.UUID, session: SessionDep, access: AccessDep
) -> dict[str, Any]:
    """Issue a new signing secret; the old one stops working immediately."""
    endpoint = await _endpoint(session, access, endpoint_id)
    _need_webhooks()
    endpoint.secret_version += 1
    audit(
        session,
        action="webhook.secret_rotated",
        entity_type="webhook",
        entity_id=endpoint.id,
        actor_id=access.user.id,
        organization_id=access.organization.id,
        secret_version=endpoint.secret_version,
    )
    await session.commit()
    await session.refresh(endpoint)
    return {
        **(await _webhook_out(session, endpoint)),
        "secret": webhook_secret(endpoint.id, endpoint.secret_version),
    }


@router.post("/webhooks/{endpoint_id}/test", response_model=DeliveryOut)
async def test_webhook(
    endpoint_id: uuid.UUID, request: Request, session: SessionDep, access: AccessDep
) -> WebhookDelivery:
    """Send a signed ``webhook.test`` event now (one attempt) and return the delivery."""
    endpoint = await _endpoint(session, access, endpoint_id)
    _need_webhooks()
    runtime = _runtime(request)
    transport = runtime.webhooks.transport if runtime is not None and runtime.webhooks else None
    delivery = await webhooks.send_test(endpoint.id, transport=transport)
    if delivery is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Webhook not found")
    return delivery


@router.get("/webhooks/{endpoint_id}/deliveries", response_model=list[DeliveryOut])
async def webhook_deliveries(
    endpoint_id: uuid.UUID,
    session: SessionDep,
    access: AccessDep,
    status_: Annotated[WebhookDeliveryStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[WebhookDelivery]:
    endpoint = await _endpoint(session, access, endpoint_id)
    stmt = select(WebhookDelivery).where(WebhookDelivery.endpoint_id == endpoint.id)
    if status_ is not None:
        stmt = stmt.where(WebhookDelivery.status == status_)
    rows = await session.scalars(stmt.order_by(WebhookDelivery.created_at.desc()).limit(limit))
    return list(rows)


@router.post("/webhooks/{endpoint_id}/retry")
async def retry_webhook_deliveries(
    endpoint_id: uuid.UUID,
    session: SessionDep,
    access: AccessDep,
    delivery_id: uuid.UUID | None = None,
) -> dict[str, int]:
    """Queue failed deliveries again (one, or all of this endpoint). Delivered events are
    never re-sent."""
    endpoint = await _endpoint(session, access, endpoint_id)
    if not endpoint.enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Enable the webhook first")
    count = await webhooks.retry_failed(session, endpoint.id, delivery_id)
    if count:
        audit(
            session,
            action="webhook.retried",
            entity_type="webhook",
            entity_id=endpoint.id,
            actor_id=access.user.id,
            organization_id=access.organization.id,
            deliveries=count,
        )
    await session.commit()
    return {"queued": count}


# --- CSV import and export ----------------------------------------------------------------


@router.get("/import/{kind}/template", response_class=Response)
async def import_template(kind: csv_io.ImportKind, access: AccessDep) -> Response:
    return Response(
        csv_io.template(kind),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{kind}-template.csv"'},
    )


async def _plan(
    session: SessionDep, access: Access, kind: csv_io.ImportKind, text: str
) -> csv_io.Plan:
    if not any(access.can(Permission.MACHINES_CONFIGURE, s) for s in access.site_ids):
        access.require(Permission.MACHINES_CONFIGURE, next(iter(access.site_ids), None))
    try:
        return await csv_io.plan(session, access, kind, text)
    except csv_io.CsvFormatError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None


@router.post("/import/{kind}/preview")
async def import_preview(
    kind: csv_io.ImportKind, body: CsvIn, session: SessionDep, access: AccessDep
) -> dict[str, Any]:
    """Validate a CSV and show what importing it would do. Changes nothing."""
    return (await _plan(session, access, kind, body.csv)).out()


@router.post("/import/{kind}/commit")
async def import_commit(
    kind: csv_io.ImportKind, request: Request, body: CsvIn, session: SessionDep, access: AccessDep
) -> dict[str, Any]:
    """Create the new rows of a CSV in one transaction. Refused (nothing created) when any
    row has an error. Existing machines and sensors are never changed."""
    plan = await _plan(session, access, kind, body.csv)
    if plan.has_errors:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {"message": "Fix the rows with errors; nothing was imported", **plan.out()},
        )
    created = csv_io.apply(session, access, plan)
    await commit(
        session,
        conflict="Some rows were created by someone else meanwhile; preview again",
        in_use=IN_USE,
    )
    runtime = _runtime(request)
    if runtime is not None and created:
        await runtime.registry.refresh()  # new machines and limits apply to ingest at once
    return {**plan.out(), "created": len(created)}


@router.get("/export/{dataset}", response_class=Response)
async def export_csv(
    dataset: csv_io.ExportKind,
    session: SessionDep,
    access: AccessDep,
    site_id: uuid.UUID | None = None,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
) -> Response:
    """CSV of the caller's sites (or one of them). Text cells that a spreadsheet would run as
    a formula are prefixed with an apostrophe."""
    scope = access.site_scope(site_id)
    header, rows = await csv_io.export_rows(session, dataset, scope, since, until)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    return Response(
        to_csv(header, rows),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{dataset}-{stamp}.csv"'},
    )


router.include_router(item_router)
