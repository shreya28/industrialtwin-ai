"""Milestone 11 storage: integrations, external data, the public API and webhooks.

* ``integrations``: one configured connector or data source (external MQTT broker, OPC UA
  server, simulated source, weather provider). ``config`` holds only non-secret settings;
  credentials are never stored here. A connector names an environment variable
  (``secret_env``, restricted to the ``ITW_SECRET_`` prefix) that holds its password or key.
* ``integration_events``: a structured log of connections, syncs, tests and errors.
* ``environment_readings``: weather observations exactly as a provider returned them, per site.
* ``api_keys`` / ``api_requests``: keys for external applications (only a SHA-256 hash is
  stored) and the per-request audit trail that also drives the rate limit.
* ``webhook_endpoints`` / ``webhook_deliveries``: subscriptions and the delivery outbox. A
  unique ``(endpoint_id, event_key)`` makes every event deliverable at most once per endpoint.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import Timestamps, UUIDPrimaryKey, str_enum


class IntegrationKind(StrEnum):
    MQTT = "mqtt"  # an external MQTT broker with a payload mapping
    OPCUA = "opcua"  # an OPC UA server, polled node by node
    SIMULATED = "simulated"  # generated readings for development and testing (labelled)
    WEATHER = "weather"  # outdoor conditions for a site from a weather provider


CONNECTOR_KINDS = frozenset(
    {IntegrationKind.MQTT, IntegrationKind.OPCUA, IntegrationKind.SIMULATED}
)


class IntegrationStatus(StrEnum):
    DISABLED = "disabled"
    CONNECTING = "connecting"
    CONNECTED = "connected"  # connectors: connected; sources: last sync succeeded
    DEGRADED = "degraded"  # working, but rejecting data or retrying
    ERROR = "error"


class WebhookDeliveryStatus(StrEnum):
    PENDING = "pending"
    DELIVERED = "delivered"
    FAILED = "failed"  # every attempt failed; can be retried by hand


class Integration(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "integrations"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_integrations_org_name"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    site_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("sites.id", ondelete="RESTRICT")
    )
    kind: Mapped[IntegrationKind] = mapped_column(str_enum(IntegrationKind, "integration_kind"))
    name: Mapped[str] = mapped_column(String(120))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # Name of the environment variable holding the credential (never the credential itself).
    secret_env: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[IntegrationStatus] = mapped_column(
        str_enum(IntegrationStatus, "integration_status"),
        default=IntegrationStatus.DISABLED,
        server_default=IntegrationStatus.DISABLED.value,
    )
    status_detail: Mapped[str | None] = mapped_column(Text)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    # Running counters since the connector last started (received, stored, rejected, ...).
    counters: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )


class IntegrationEvent(UUIDPrimaryKey, Base):
    __tablename__ = "integration_events"
    __table_args__ = (Index("ix_integration_events_integration_at", "integration_id", "at"),)

    integration_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("integrations.id", ondelete="CASCADE")
    )
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    level: Mapped[str] = mapped_column(String(8))  # info | warning | error
    kind: Mapped[str] = mapped_column(String(32))  # connected, disconnected, sync, test, ...
    message: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class EnvironmentReading(UUIDPrimaryKey, Base):
    """One weather observation for a site, as returned by the provider (nothing derived)."""

    __tablename__ = "environment_readings"
    __table_args__ = (
        UniqueConstraint(
            "site_id", "provider", "observed_at", name="uq_environment_site_provider_time"
        ),
        Index("ix_environment_readings_site_observed", "site_id", "observed_at"),
    )

    site_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("sites.id", ondelete="CASCADE"))
    integration_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("integrations.id", ondelete="SET NULL")
    )
    provider: Mapped[str] = mapped_column(String(32))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    temperature_c: Mapped[float | None] = mapped_column(Float)
    relative_humidity_pct: Mapped[float | None] = mapped_column(Float)
    pressure_hpa: Mapped[float | None] = mapped_column(Float)
    wind_speed_ms: Mapped[float | None] = mapped_column(Float)
    precipitation_mm: Mapped[float | None] = mapped_column(Float)


class ApiKey(UUIDPrimaryKey, Base):
    __tablename__ = "api_keys"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(120))
    # Shown in lists so people can recognise a key; the rest of the key is never stored.
    prefix: Mapped[str] = mapped_column(String(16), unique=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scopes: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    # Sites the key may reach. Empty with all_sites=False reaches nothing.
    all_sites: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    site_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    rate_limit_per_minute: Mapped[int | None] = mapped_column(Integer)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ApiRequest(Base):
    """One request made with an API key (the audit trail and the rate-limit counter)."""

    __tablename__ = "api_requests"
    __table_args__ = (Index("ix_api_requests_key_at", "api_key_id", "at"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    api_key_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("api_keys.id", ondelete="CASCADE")
    )
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    method: Mapped[str] = mapped_column(String(8))
    path: Mapped[str] = mapped_column(String(300))
    status_code: Mapped[int] = mapped_column(Integer)
    duration_ms: Mapped[int] = mapped_column(Integer)
    client_ip: Mapped[str | None] = mapped_column(String(64))


class WebhookEndpoint(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "webhook_endpoints"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(120))
    url: Mapped[str] = mapped_column(String(500))
    events: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    # None: every site of the organization; otherwise only events from these sites.
    site_ids: Mapped[list[str] | None] = mapped_column(JSONB)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # The signing secret is derived from INTEGRATIONS_SECRET_KEY, the endpoint id and this
    # version; rotating bumps the version. Nothing secret is stored.
    secret_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # Events newer than this have been scanned into deliveries.
    cursor_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    disabled_reason: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )


class WebhookDelivery(UUIDPrimaryKey, Base):
    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        UniqueConstraint("endpoint_id", "event_key", name="uq_webhook_deliveries_event"),
        Index("ix_webhook_deliveries_due", "status", "next_attempt_at"),
        Index("ix_webhook_deliveries_endpoint_created", "endpoint_id", "created_at"),
    )

    endpoint_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("webhook_endpoints.id", ondelete="CASCADE")
    )
    event_key: Mapped[str] = mapped_column(String(200))
    event_type: Mapped[str] = mapped_column(String(48))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[WebhookDeliveryStatus] = mapped_column(
        str_enum(WebhookDeliveryStatus, "webhook_delivery_status"),
        default=WebhookDeliveryStatus.PENDING,
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status_code: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
