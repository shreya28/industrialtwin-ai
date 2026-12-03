import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

CONTEXT_KEYS = ("machine_id", "site_id", "incident_id", "alert_id", "work_order_id")


class PageContext(BaseModel):
    """What the user was looking at when they opened the copilot."""

    model_config = ConfigDict(extra="forbid")

    machine_id: uuid.UUID | None = None
    site_id: uuid.UUID | None = None
    incident_id: uuid.UUID | None = None
    alert_id: uuid.UUID | None = None
    work_order_id: uuid.UUID | None = None
    page: (
        Literal[
            "machine", "site", "fleet", "alert", "incident", "analytics", "maintenance", "anomalies"
        ]
        | None
    ) = None

    def as_dict(self) -> dict[str, str]:
        return {k: str(v) for k, v in self.model_dump(exclude_none=True).items()}


class CopilotStatus(BaseModel):
    enabled: bool
    provider: str
    configured: bool
    mode: Literal["model", "grounded"]
    model: str | None
    fast_model: str | None
    server_side_fallback: bool
    requests_per_minute: int
    daily_token_limit: int
    tokens_used_today: int
    max_tool_calls: int
    tools: list[str]


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=200)
    context: PageContext | None = None


class ConversationPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)


class ConversationSummary(BaseModel):
    id: uuid.UUID
    title: str
    context: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    messages: int
    last_message_at: datetime | None


class SourceOut(BaseModel):
    type: str
    id: str
    label: str
    link: str | None
    at: str | None


class ToolCallOut(BaseModel):
    name: str
    input: dict[str, Any]
    ok: bool
    error: str | None
    duration_ms: int
    records: int


class MessageOut(BaseModel):
    id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    mode: Literal["model", "grounded", "error"] | None
    sources: list[SourceOut]
    tool_calls: list[ToolCallOut]
    chart: dict[str, Any] | None
    actions: list[dict[str, Any]]
    warnings: list[str]
    model: str | None
    error: str | None
    site_ids: list[str] = Field(default_factory=list, description="Sites whose data it holds")
    withheld: bool = Field(
        default=False,
        description="The answer used data from a site you can no longer access",
    )


class ConversationOut(ConversationSummary):
    message_list: list[MessageOut]


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=4_000)
    context: PageContext | None = None


class ExchangeOut(BaseModel):
    conversation: ConversationSummary
    user_message: MessageOut | None
    assistant_message: MessageOut


class FactOut(BaseModel):
    statement: str
    source: str
    at: str | None
    link: str | None
    level: Literal["info", "warning", "alarm"]


class PredictionEvidence(BaseModel):
    kind: Literal["health", "anomaly"]
    statement: str
    model_version: str | None
    confidence: str | None
    data_completeness: float | None
    at: str | None
    stale: bool
    link: str | None


class DiagnosisOut(BaseModel):
    machine: dict[str, Any]
    generated_at: str
    facts: list[FactOut]
    predictions: list[PredictionEvidence]
    unavailable: list[str]
    freshness: dict[str, Any]
    evidence_coverage: Literal["low", "medium", "high"] = Field(
        description="How much evidence there is and how fresh it is; not a probability"
    )
    coverage_reasons: list[str]
    interpretation: str | None = Field(description="AI interpretation; null without a model")
    interpretation_note: str
    mode: Literal["model", "grounded"]
    sources: list[SourceOut]


class MaintenanceOut(BaseModel):
    predictive: list[dict[str, Any]]
    operational: list[dict[str, Any]]
    open_work_orders: list[dict[str, Any]]
    can_create_work_orders: bool
    sources: list[SourceOut]
    unavailable: list[str]


class UsageBucket(BaseModel):
    kind: str
    mode: str
    requests: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    cost_usd: float | None
    avg_latency_ms: int
    errors: int


class UsageOut(BaseModel):
    scope: Literal["me", "organization"]
    days: int
    requests: int
    tokens: int
    cost_usd: float | None
    cost_note: str
    errors: int
    avg_latency_ms: int
    by_kind: list[UsageBucket]
    daily_token_limit: int
    tokens_used_today: int
