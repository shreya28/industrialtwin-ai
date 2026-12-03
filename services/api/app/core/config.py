"""Application settings, loaded from environment variables (never hardcoded)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "IndustrialTwin AI API"
    environment: Literal["development", "test", "staging", "production"] = "development"
    log_level: str = "INFO"
    api_v1_prefix: str = "/api/v1"

    # Comma-separated list of allowed browser origins.
    cors_origins: str = "http://localhost:3000"

    database_url: PostgresDsn = Field(
        description="Async SQLAlchemy URL, e.g. postgresql+asyncpg://user:pass@host:5432/db",
    )
    redis_url: RedisDsn = Field(description="Redis URL, e.g. redis://localhost:6379/0")

    # Seconds to wait for a dependency before reporting it unavailable in health checks.
    dependency_timeout_seconds: float = 2.0

    # --- MQTT telemetry ingestion ---
    mqtt_enabled: bool = True
    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    mqtt_username: str | None = None
    mqtt_password: str | None = None
    mqtt_client_id: str = "industrialtwin-api"
    # Keep a broker-side session so readings sent during an API restart are not lost.
    # Requires a unique, stable MQTT_CLIENT_ID per API instance.
    mqtt_persistent_session: bool = True

    # A machine with no telemetry for this long is marked OFFLINE.
    machine_stale_after_s: float = Field(default=10.0, gt=0)
    # Readings are written in batches: whichever comes first.
    ingest_batch_size: int = Field(default=500, ge=1, le=10_000)
    ingest_flush_interval_s: float = Field(default=0.5, gt=0, le=10)
    ingest_queue_size: int = Field(default=10_000, ge=100)
    # --- Predictive maintenance (ml/) ---
    predictions_enabled: bool = True
    # Directory with trained bundles (contains LATEST); relative paths resolve from the cwd.
    model_dir: str = "../../ml/artifacts"
    prediction_interval_s: float = Field(default=60.0, ge=5, le=3_600)
    # Raw history fed to the model for each prediction (it needs >= 30 min of data).
    prediction_window_min: int = Field(default=120, ge=30, le=24 * 60)
    # Milestone 5: PSI/KS drift checks against the training references.
    drift_interval_s: float = Field(default=900.0, ge=60, le=24 * 3_600)

    # --- Digital twin (milestone 6) ---
    # Nameplate data of the machines (the simulator's fleet.json). Without it the simulation
    # lab endpoints return 503. RL policies are read from <MODEL_DIR>/rl/<machine>/.
    fleet_file: str | None = None

    # --- Alerts, incidents and maintenance (milestone 7) ---
    alerts_enabled: bool = True
    # How often the alert engine re-evaluates every machine's conditions.
    alert_interval_s: float = Field(default=15.0, ge=1, le=3_600)
    # A condition must stay absent this long before its alert resolves itself, so a value
    # hovering at a limit updates one alert instead of opening a new one each time.
    alert_clear_hold_s: float = Field(default=60.0, ge=0, le=24 * 3_600)
    # Remind assignees of work orders due within this many hours.
    maintenance_notice_h: float = Field(default=24.0, ge=0, le=24 * 30)
    # Comma-separated delivery channels. Only "in_app" exists; email/push are not built.
    notification_channels: str = "in_app"

    # --- Analytics (milestone 9) ---
    # Background jobs: 15-minute rollups of new readings, and recommendation generation.
    analytics_enabled: bool = True
    analytics_interval_s: float = Field(default=60.0, ge=5, le=3_600)
    recommendation_interval_s: float = Field(default=900.0, ge=60, le=24 * 3_600)

    # --- AI Copilot (milestone 10) ---
    # Provider: "anthropic" (needs ANTHROPIC_API_KEY, read by the Anthropic SDK) or "none".
    # Without a working provider the copilot still answers in grounded fallback mode: facts
    # from the same tools, rendered without a language model.
    copilot_enabled: bool = True
    copilot_provider: Literal["anthropic", "none"] = "anthropic"
    anthropic_api_key: SecretStr | None = None
    # Model routing: the main model answers questions and writes diagnoses; the fast model
    # titles conversations.
    copilot_model: str = "claude-opus-5-5"
    copilot_fast_model: str = "claude-haiku-5-5"
    copilot_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    copilot_diagnosis_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    copilot_max_tokens: int = Field(default=8_000, ge=256, le=64_000)
    copilot_timeout_s: float = Field(default=60.0, gt=0, le=600)
    copilot_max_tool_calls: int = Field(default=10, ge=1, le=40)
    # Per-user limits, counted from the usage log (so they hold across API processes).
    copilot_requests_per_minute: int = Field(default=10, ge=1, le=1_000)
    copilot_daily_token_limit: int = Field(default=400_000, ge=1_000)
    # Estimated cost, USD per million tokens: "model=input/output[/cache_read],..." (cache
    # reads are priced as input when no cache price is given, so estimates err high).
    # Defaults are list prices at the time of writing; override when they change.
    copilot_prices: str = (
        "claude-opus-5-5=4/20/0.2,claude-haiku-5-5=0.1/0.5,claude-sonnet-5-5=2/10/0.1"
    )

    # --- Integrations (milestone 11) ---
    # Connectors (external MQTT, OPC UA, simulated), weather adapters and webhook delivery run
    # inside the API process when enabled. The public API and CSV import/export do not depend
    # on this switch.
    integrations_enabled: bool = True
    # Derives webhook signing secrets (HMAC). Without it webhooks cannot be created or sent.
    # Changing it invalidates every webhook secret.
    integrations_secret_key: SecretStr | None = None
    # How often connector status and counters are written to the database.
    integration_status_interval_s: float = Field(default=15.0, ge=1, le=600)
    # Webhook delivery: scan interval, timeout and attempts before a delivery is failed.
    webhook_interval_s: float = Field(default=5.0, ge=0.5, le=600)
    webhook_timeout_s: float = Field(default=10.0, gt=0, le=60)
    webhook_max_attempts: int = Field(default=6, ge=1, le=20)
    # Consecutive failed deliveries before an endpoint is switched off.
    webhook_disable_after_failures: int = Field(default=50, ge=1, le=10_000)
    # Targets must be https on public addresses unless these are set (local testing only).
    webhook_allow_http: bool = False
    webhook_allow_private_targets: bool = False
    # Public API: requests per minute per key unless the key sets its own lower limit.
    api_key_requests_per_minute: int = Field(default=120, ge=1, le=100_000)
    # Public API request log retention.
    api_request_retention_days: int = Field(default=30, ge=1, le=3_650)
    # Weather providers. Open-Meteo needs no key; OpenWeatherMap reads its key from the
    # integration's secret_env variable.
    open_meteo_url: str = "https://api.open-meteo.com/v1/forecast"
    openweathermap_url: str = "https://api.openweathermap.org/data/2.5/weather"
    weather_timeout_s: float = Field(default=10.0, gt=0, le=60)

    # --- Organizations and access control (milestone 8) ---
    # Signed-in sessions last this long (then the user signs in again).
    session_ttl_hours: float = Field(default=12.0, gt=0, le=24 * 30)
    # Mark the session cookie Secure (HTTPS only). Defaults to on outside development/test.
    session_cookie_secure: bool | None = None
    # Invitation links expire after this many hours.
    invitation_ttl_hours: float = Field(default=72.0, gt=0, le=24 * 30)
    # Failed sign-ins per email (per API process) before a short lock-out.
    login_max_failures: int = Field(default=5, ge=1, le=100)
    login_lockout_s: float = Field(default=300.0, ge=0, le=24 * 3_600)
    # The organization whose admins control deployment-wide things: the simulator, the model
    # registry and forced evaluations. Fleet registration also puts sites here.
    platform_org_slug: str = "default"
    # Base URL of the web app, used to build invitation links.
    web_base_url: str = "http://localhost:3000"

    # How long simulator control endpoints wait for the simulator to acknowledge.
    simulator_command_timeout_s: float = Field(default=3.0, gt=0, le=30)

    @property
    def notification_channel_list(self) -> list[str]:
        return [c.strip() for c in self.notification_channels.split(",") if c.strip()]

    @property
    def cookie_secure(self) -> bool:
        if self.session_cookie_secure is not None:
            return self.session_cookie_secure
        return self.environment not in ("development", "test")

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()  # required values come from the environment
