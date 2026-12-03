"""Validated, non-secret configuration for each integration kind, and the payload mapping
used by the external MQTT connector.

Configuration never contains a password or key. Each model forbids unknown fields, so a
typo is reported instead of silently ignored, and a field named like a credential cannot be
smuggled into the stored JSON.
"""

import json
import math
import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from industrialtwin_common.messages import (
    MAX_FUTURE_SKEW,
    METRIC_FIELDS,
    Metrics,
    TelemetryMessage,
)
from industrialtwin_common.topics import validate_id
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.models import IntegrationKind

MAX_PAYLOAD_BYTES = 64 * 1024
# Deterministic message ids: the same reading delivered twice gets the same id.
_MESSAGE_NS = uuid.UUID("8f1d2c5e-6b0a-4c1e-9a77-1b2f3c4d5e6f")

Hostname = Annotated[str, Field(min_length=1, max_length=253, pattern=r"^[A-Za-z0-9.\-]+$")]
Path = Annotated[
    str, Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_\-]+(\.[A-Za-z0-9_\-]+)*$")
]
Tag = Annotated[str, Field(min_length=1, max_length=32)]


class _Config(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _check_metrics(mapping: dict[str, Any]) -> None:
    unknown = sorted(set(mapping) - set(METRIC_FIELDS))
    if unknown:
        raise ValueError(f"unknown metrics {unknown}; allowed: {', '.join(METRIC_FIELDS)}")
    if not mapping:
        raise ValueError("map at least one metric")


def _check_topic_filter(topic: str) -> str:
    if not topic or len(topic) > 200 or "\x00" in topic:
        raise ValueError("invalid topic filter")
    levels = topic.split("/")
    for i, level in enumerate(levels):
        if "#" in level and (level != "#" or i != len(levels) - 1):
            raise ValueError(f"'#' must be the whole last level: {topic}")
        if "+" in level and level != "+":
            raise ValueError(f"'+' must be a whole level: {topic}")
    return topic


class MqttConfig(_Config):
    """An external MQTT broker (e.g. a plant gateway) with a JSON payload mapping."""

    host: Hostname
    port: int = Field(default=8883, ge=1, le=65_535)
    # TLS is on by default; turn it off only for brokers on a trusted local network.
    tls: bool = True
    tls_ca_file: str | None = Field(default=None, max_length=300)
    username: str | None = Field(default=None, max_length=120)
    client_id: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_\-.]+$")
    topics: list[str] = Field(min_length=1, max_length=20)
    qos: Literal[0, 1] = 1
    # Where the machine identity comes from: a topic level (0-based) or a payload field.
    machine_from: Literal["topic", "payload"] = "topic"
    machine_topic_level: int | None = Field(default=None, ge=0, le=20)
    machine_field: Path | None = None
    # Optional translation from the source's identifiers to machine tags.
    machine_map: dict[str, Tag] = Field(default_factory=dict, max_length=1_000)
    # Without a timestamp field the time of receipt is used (and documented as such).
    timestamp_field: Path | None = None
    timestamp_format: Literal["iso", "epoch_s", "epoch_ms"] = "iso"
    seq_field: Path | None = None
    metrics: dict[str, Path]
    # Keep at most one reading per machine per interval (0 keeps everything).
    min_interval_s: float = Field(default=0, ge=0, le=3_600)

    @field_validator("topics")
    @classmethod
    def _topics(cls, value: list[str]) -> list[str]:
        return [_check_topic_filter(t) for t in value]

    @model_validator(mode="after")
    def _identity(self) -> "MqttConfig":
        _check_metrics(self.metrics)
        if self.machine_from == "topic" and self.machine_topic_level is None:
            raise ValueError("machine_topic_level is required when machine_from is 'topic'")
        if self.machine_from == "payload" and not self.machine_field:
            raise ValueError("machine_field is required when machine_from is 'payload'")
        return self


class OpcuaMachine(_Config):
    tag: Tag
    # metric -> NodeId string, e.g. "ns=2;s=Pump1.Temperature" or "ns=2;i=1005"
    nodes: dict[str, Annotated[str, Field(min_length=3, max_length=200)]]

    @model_validator(mode="after")
    def _nodes(self) -> "OpcuaMachine":
        _check_metrics(self.nodes)
        for node in self.nodes.values():
            if not re.fullmatch(r"(ns=\d+;)?[isgb]=.+", node):
                raise ValueError(f"not an OPC UA NodeId: {node}")
        return self


class OpcuaConfig(_Config):
    """An OPC UA server polled node by node (security policy None; see the docs)."""

    endpoint: str = Field(pattern=r"^opc\.tcp://[A-Za-z0-9.\-]+(:\d{1,5})?(/.*)?$", max_length=300)
    username: str | None = Field(default=None, max_length=120)
    sampling_interval_s: float = Field(default=5.0, ge=0.5, le=3_600)
    timeout_s: float = Field(default=10.0, ge=1, le=60)
    machines: list[OpcuaMachine] = Field(min_length=1, max_length=200)


class SimulatedConfig(_Config):
    """Generated readings for development and testing. Stored readings carry simulation
    ground truth, so they are always distinguishable from real data."""

    interval_s: float = Field(default=5.0, ge=0.5, le=3_600)
    # Machine tags at the integration's site; empty means every machine there.
    tags: list[Tag] = Field(default_factory=list, max_length=200)
    seed: int | None = None


class WeatherConfig(_Config):
    provider: Literal["open_meteo", "openweathermap"] = "open_meteo"
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    interval_s: float = Field(default=900, ge=300, le=86_400)


CONFIG_MODELS: dict[IntegrationKind, type[_Config]] = {
    IntegrationKind.MQTT: MqttConfig,
    IntegrationKind.OPCUA: OpcuaConfig,
    IntegrationKind.SIMULATED: SimulatedConfig,
    IntegrationKind.WEATHER: WeatherConfig,
}

# Which kinds read a credential from secret_env, and whether it is required.
SECRET_NEEDS: dict[IntegrationKind, Literal["none", "optional", "required"]] = {
    IntegrationKind.MQTT: "optional",  # with a username
    IntegrationKind.OPCUA: "optional",  # with a username
    IntegrationKind.SIMULATED: "none",
    IntegrationKind.WEATHER: "optional",  # required for openweathermap
}


def parse_config(kind: IntegrationKind, raw: dict[str, Any]) -> _Config:
    """Validate configuration (raises pydantic ValidationError)."""
    return CONFIG_MODELS[kind].model_validate(raw)


def config_errors(exc: ValidationError) -> list[str]:
    out = []
    for err in exc.errors()[:10]:
        loc = ".".join(str(p) for p in err["loc"]) or "config"
        out.append(f"{loc}: {err['msg']}")
    return out


# --- payload mapping (external MQTT) ------------------------------------------------------


class MappingError(ValueError):
    """A payload could not be turned into a reading; the message says why."""


def get_path(data: Any, path: str) -> Any:
    """Follow a dot path through objects and lists ("values.0.temp"); None when absent."""
    current = data
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        else:
            return None
        if current is None:
            return None
    return current


def parse_number(value: Any, name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise MappingError(f"{name}: expected a number, got a boolean")
    if isinstance(value, int | float):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            raise MappingError(f"{name}: not a number") from None
    else:
        raise MappingError(f"{name}: expected a number")
    if not math.isfinite(number):
        raise MappingError(f"{name}: not a finite number")
    return number


def _timestamp(value: Any, fmt: str) -> datetime:
    try:
        if fmt == "iso":
            if not isinstance(value, str):
                raise MappingError("timestamp: expected an ISO 8601 string")
            ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if ts.tzinfo is None:
                raise MappingError("timestamp: needs a time zone (e.g. Z or +00:00)")
        else:
            number = parse_number(value, "timestamp")
            if number is None:
                raise MappingError("timestamp: missing")
            ts = datetime.fromtimestamp(number / (1000 if fmt == "epoch_ms" else 1), UTC)
    except (ValueError, OverflowError, OSError) as exc:
        if isinstance(exc, MappingError):
            raise
        raise MappingError("timestamp: not a valid time") from None
    ts = ts.astimezone(UTC)
    if ts - datetime.now(UTC) > MAX_FUTURE_SKEW:
        raise MappingError("timestamp: too far in the future")
    return ts


def message_id_for(integration_id: uuid.UUID, tag: str, ts: datetime) -> uuid.UUID:
    return uuid.uuid5(_MESSAGE_NS, f"{integration_id}:{tag}:{ts.isoformat()}")


def build_message(
    *,
    integration_id: uuid.UUID,
    site_code: str,
    tag: str,
    timestamp: datetime,
    metrics: dict[str, float | None],
    seq: int = 0,
) -> TelemetryMessage:
    """A ``TelemetryMessage`` from mapped values (raises MappingError on bad values)."""
    if all(v is None for v in metrics.values()):
        raise MappingError("no mapped metric has a value")
    try:
        validate_id(tag, "machine")
        return TelemetryMessage(
            message_id=message_id_for(integration_id, tag, timestamp),
            factory_id=site_code,
            machine_id=tag,
            timestamp=timestamp,
            seq=max(seq, 0),
            metrics=Metrics(**metrics),
        )
    except (ValidationError, ValueError) as exc:
        if isinstance(exc, ValidationError):
            first = exc.errors()[0]
            where = ".".join(str(p) for p in first["loc"])
            raise MappingError(f"{where}: {first['msg']}") from None
        raise MappingError(str(exc)) from None


def map_mqtt_payload(
    cfg: MqttConfig,
    topic: str,
    payload: bytes,
    *,
    integration_id: uuid.UUID,
    site_code: str,
    received_at: datetime,
) -> TelemetryMessage:
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise MappingError("payload larger than 64 KiB")
    try:
        data = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise MappingError("payload is not JSON") from None
    if not isinstance(data, dict):
        raise MappingError("payload must be a JSON object")

    if cfg.machine_from == "topic":
        levels = topic.split("/")
        level = cfg.machine_topic_level or 0
        if level >= len(levels):
            raise MappingError(f"topic has no level {level}")
        source_id: Any = levels[level]
    else:
        source_id = get_path(data, cfg.machine_field or "")
    if not isinstance(source_id, str | int) or isinstance(source_id, bool) or source_id == "":
        raise MappingError("machine identifier missing")
    tag = cfg.machine_map.get(str(source_id), str(source_id))

    if cfg.timestamp_field:
        raw_ts = get_path(data, cfg.timestamp_field)
        if raw_ts is None:
            raise MappingError("timestamp missing")
        ts = _timestamp(raw_ts, cfg.timestamp_format)
    else:
        ts = received_at

    seq = 0
    if cfg.seq_field:
        raw_seq = parse_number(get_path(data, cfg.seq_field), "seq")
        seq = int(raw_seq) if raw_seq is not None else 0

    metrics = {name: parse_number(get_path(data, path), name) for name, path in cfg.metrics.items()}
    return build_message(
        integration_id=integration_id,
        site_code=site_code,
        tag=tag,
        timestamp=ts,
        metrics=metrics,
        seq=seq,
    )
