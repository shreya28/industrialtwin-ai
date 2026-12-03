import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from app.integrations.api_keys import Scope
from app.integrations.secrets import SECRET_ENV_HELP, valid_secret_env
from app.integrations.webhooks import EVENT_TYPES
from app.models import IntegrationKind, IntegrationStatus, WebhookDeliveryStatus

Name = Annotated[str, Field(min_length=1, max_length=120)]


def _secret_env(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if not valid_secret_env(value):
        raise ValueError(f"secret_env {SECRET_ENV_HELP}")
    return value


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IntegrationCreate(_In):
    kind: IntegrationKind
    name: Name
    site_id: uuid.UUID
    config: dict[str, Any]
    secret_env: str | None = None
    enabled: bool = False

    _check_secret = field_validator("secret_env")(_secret_env)


class IntegrationUpdate(_In):
    name: Name | None = None
    site_id: uuid.UUID | None = None
    config: dict[str, Any] | None = None
    secret_env: str | None = None
    enabled: bool | None = None

    _check_secret = field_validator("secret_env")(_secret_env)


class IntegrationOut(BaseModel):
    id: uuid.UUID
    kind: IntegrationKind
    name: str
    site_id: uuid.UUID | None
    site_code: str | None
    enabled: bool
    config: dict[str, Any]
    secret_env: str | None
    # Whether the named variable is set in this API process (its value is never returned).
    secret_configured: bool
    status: IntegrationStatus
    status_detail: str | None
    simulated: bool
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_error_at: datetime | None
    last_error: str | None
    counters: dict[str, Any]
    running: bool
    created_at: datetime
    updated_at: datetime


class IntegrationEventOut(BaseModel):
    at: datetime
    level: str
    kind: str
    message: str
    detail: dict[str, Any]


class TestOut(BaseModel):
    ok: bool
    message: str
    detail: dict[str, Any]
    simulated: bool


class ApiKeyCreate(_In):
    name: Name
    scopes: list[Scope] = Field(min_length=1)
    all_sites: bool = False
    site_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    expires_at: AwareDatetime | None = None
    rate_limit_per_minute: int | None = Field(default=None, ge=1, le=100_000)


class ApiKeyOut(BaseModel):
    id: uuid.UUID
    name: str
    prefix: str
    scopes: list[str]
    all_sites: bool
    site_ids: list[uuid.UUID]
    rate_limit_per_minute: int
    created_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None
    active: bool
    requests_24h: int


class ApiKeyCreated(ApiKeyOut):
    # Shown once; only its hash is stored.
    key: str


class ApiRequestOut(BaseModel):
    at: datetime
    method: str
    path: str
    status_code: int
    duration_ms: int
    client_ip: str | None


EventType = Literal[
    "alert.critical", "incident.created", "work_order.updated", "machine.status_changed"
]
assert set(EventType.__args__) == set(EVENT_TYPES)  # type: ignore[attr-defined]


class WebhookCreate(_In):
    name: Name
    url: Annotated[str, Field(min_length=8, max_length=500)]
    events: list[EventType] = Field(min_length=1)
    site_ids: list[uuid.UUID] | None = None
    enabled: bool = True


class WebhookUpdate(_In):
    name: Name | None = None
    url: Annotated[str, Field(min_length=8, max_length=500)] | None = None
    events: list[EventType] | None = Field(default=None, min_length=1)
    site_ids: list[uuid.UUID] | None = None
    all_sites: bool | None = None  # true clears site_ids (every site)
    enabled: bool | None = None


class WebhookOut(BaseModel):
    id: uuid.UUID
    name: str
    url: str
    events: list[str]
    site_ids: list[uuid.UUID] | None
    enabled: bool
    disabled_reason: str | None
    secret_version: int
    consecutive_failures: int
    last_success_at: datetime | None
    last_failure_at: datetime | None
    pending: int
    failed: int
    delivered_24h: int
    created_at: datetime


class WebhookCreated(WebhookOut):
    # Shown once (and again only by rotating it).
    secret: str


class DeliveryOut(BaseModel):
    id: uuid.UUID
    event_type: str
    event_key: str
    status: WebhookDeliveryStatus
    attempts: int
    next_attempt_at: datetime | None
    last_attempt_at: datetime | None
    last_status_code: int | None
    last_error: str | None
    created_at: datetime
    delivered_at: datetime | None
    is_test: bool
    payload: dict[str, Any]


class CsvIn(_In):
    csv: Annotated[str, Field(min_length=1, max_length=1_100_000)]
