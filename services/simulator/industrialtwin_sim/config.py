from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from industrialtwin_sim.fleet import DEFAULT_FLEET_FILE


class SimSettings(BaseSettings):
    """Simulator configuration, read from SIM_* environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="SIM_", env_file=".env", extra="ignore", env_ignore_empty=True
    )

    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    mqtt_username: str | None = None
    mqtt_password: str | None = None
    client_id: str = "industrialtwin-simulator"

    fleet_file: Path = DEFAULT_FLEET_FILE
    publish_interval_s: float = Field(default=1.0, ge=0.2, le=60)
    time_scale: float = Field(default=1.0, ge=1, le=600)
    autostart: bool = True
    seed: int | None = None
    status_interval_s: float = Field(default=5.0, gt=0)
    log_level: str = "INFO"
