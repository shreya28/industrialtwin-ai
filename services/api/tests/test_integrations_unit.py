"""Milestone 11 units without a database: configuration and payload mapping, secrets,
webhook signatures, the webhook target guard, weather parsing and connector retries.

Tests marked ``simulated_external`` stand in for an external system (a fake connector
session, a canned provider response); none of them contacts a real external service."""

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.core.config import get_settings
from app.integrations import webhooks
from app.integrations.config import (
    MappingError,
    MqttConfig,
    OpcuaConfig,
    WeatherConfig,
    map_mqtt_payload,
)
from app.integrations.connectors import Connector, ConnectorContext, ProbeResult
from app.integrations.secrets import (
    SecretUnavailableError,
    org_secret_prefix,
    read_secret,
    redact,
    valid_secret_env,
    webhook_secret,
)
from app.integrations.weather import (
    WeatherError,
    fetch_observation,
    parse_open_meteo,
    parse_openweathermap,
)
from app.models import IntegrationKind, IntegrationStatus
from app.telemetry.hub import Hub
from app.telemetry.ingest import IngestService
from app.telemetry.registry import MachineRegistry

INTEGRATION = uuid.UUID("11111111-2222-3333-4444-555555555555")
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def mqtt_cfg(**overrides: Any) -> MqttConfig:
    base: dict[str, Any] = {
        "host": "broker.plant.example",
        "topics": ["plant/+/telemetry"],
        "machine_from": "topic",
        "machine_topic_level": 1,
        "timestamp_field": "ts",
        "metrics": {"temperature_c": "data.temp", "vibration_mm_s": "data.vib"},
    }
    return MqttConfig.model_validate({**base, **overrides})


def payload(**fields: Any) -> bytes:
    body = {"ts": "2026-12-01T11:59:00Z", "data": {"temp": 61.5, "vib": "2.4"}}
    body.update(fields)
    return json.dumps(body).encode()


# --- configuration ------------------------------------------------------------------------


def test_mqtt_config_defaults_to_tls_and_rejects_unknown_or_secret_fields() -> None:
    cfg = mqtt_cfg()
    assert cfg.tls is True and cfg.port == 8883
    with pytest.raises(ValidationError, match="Extra inputs"):
        mqtt_cfg(password="hunter2")  # noqa: S106 - credentials never go in stored configuration
    with pytest.raises(ValidationError, match="unknown metrics"):
        mqtt_cfg(metrics={"oil_temp": "x"})
    with pytest.raises(ValidationError, match="machine_topic_level"):
        mqtt_cfg(machine_topic_level=None)
    with pytest.raises(ValidationError, match="'#'"):
        mqtt_cfg(topics=["plant/#/x"])


def test_opcua_config_checks_node_ids_and_endpoint() -> None:
    ok = OpcuaConfig.model_validate(
        {
            "endpoint": "opc.tcp://plc.local:4840",
            "machines": [{"tag": "PMP-1", "nodes": {"temperature_c": "ns=2;s=Pump.Temp"}}],
        }
    )
    assert ok.sampling_interval_s == 5.0
    with pytest.raises(ValidationError, match="NodeId"):
        OpcuaConfig.model_validate(
            {
                "endpoint": "opc.tcp://plc.local:4840",
                "machines": [{"tag": "PMP-1", "nodes": {"temperature_c": "Pump.Temp"}}],
            }
        )
    with pytest.raises(ValidationError):
        OpcuaConfig.model_validate({"endpoint": "http://plc.local", "machines": []})


# --- payload mapping ----------------------------------------------------------------------


def test_mqtt_mapping_builds_a_validated_reading_with_a_stable_id() -> None:
    cfg = mqtt_cfg(machine_map={"pump1": "PMP-1"})
    msg = map_mqtt_payload(
        cfg,
        "plant/pump1/telemetry",
        payload(),
        integration_id=INTEGRATION,
        site_code="CHN-01",
        received_at=NOW,
    )
    assert (msg.factory_id, msg.machine_id) == ("CHN-01", "PMP-1")
    assert msg.metrics.temperature_c == 61.5 and msg.metrics.vibration_mm_s == 2.4
    assert msg.timestamp == datetime(2026, 12, 1, 11, 59, tzinfo=UTC)
    # Redelivery of the same reading maps to the same message id.
    again = map_mqtt_payload(
        cfg,
        "plant/pump1/telemetry",
        payload(),
        integration_id=INTEGRATION,
        site_code="CHN-01",
        received_at=NOW,
    )
    assert again.message_id == msg.message_id


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (b"not json", "not JSON"),
        (b"[1, 2]", "JSON object"),
        (payload(data={"temp": True}), "boolean"),
        (payload(data={"temp": "NaN"}), "finite"),
        (payload(data={"temp": "hot"}), "not a number"),
        (payload(data={"temp": 9_999}), "temperature_c"),  # outside plausibility bounds
        (payload(data={}), "no mapped metric"),
        (payload(ts=None), "timestamp missing"),
        (payload(ts="2026-12-01T11:59:00"), "time zone"),
        (payload(ts=(datetime.now(UTC) + timedelta(hours=2)).isoformat()), "future"),
        (b"{" + b" " * 70_000 + b"}", "64 KiB"),
    ],
)
def test_mqtt_mapping_rejects_malformed_payloads(body: bytes, error: str) -> None:
    with pytest.raises(MappingError, match=error):
        map_mqtt_payload(
            mqtt_cfg(),
            "plant/PMP-1/telemetry",
            body,
            integration_id=INTEGRATION,
            site_code="CHN-01",
            received_at=NOW,
        )


def test_mqtt_mapping_reads_identity_and_epoch_time_from_the_payload() -> None:
    cfg = mqtt_cfg(
        machine_from="payload",
        machine_topic_level=None,
        machine_field="device.tag",
        timestamp_format="epoch_ms",
    )
    body = json.dumps({"device": {"tag": "FAN-2"}, "ts": 1_764_590_340_000, "data": {"temp": 40}})
    msg = map_mqtt_payload(
        cfg, "x", body.encode(), integration_id=INTEGRATION, site_code="S1", received_at=NOW
    )
    assert msg.machine_id == "FAN-2"
    assert msg.timestamp == datetime.fromtimestamp(1_764_590_340, UTC)
    with pytest.raises(MappingError, match="machine identifier"):
        map_mqtt_payload(
            cfg, "x", payload(), integration_id=INTEGRATION, site_code="S1", received_at=NOW
        )


# --- secrets ------------------------------------------------------------------------------


def test_secret_variables_are_restricted_to_the_integration_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert valid_secret_env("ITW_SECRET_PLANT_BROKER")
    for bad in ("DATABASE_URL", "ITW_SECRET_", "itw_secret_x", "ITW_SECRET_A-B"):
        assert not valid_secret_env(bad)
    monkeypatch.setenv("ITW_SECRET_TEST_ONE", "s3cret-value")
    platform = get_settings().platform_org_slug
    assert read_secret("ITW_SECRET_TEST_ONE", platform) == "s3cret-value"
    assert read_secret("ITW_SECRET_NOT_SET_ANYWHERE", platform) is None
    with pytest.raises(SecretUnavailableError):
        read_secret("DATABASE_URL", platform)
    # Other organizations are bound to their own prefix (milestone 12).
    with pytest.raises(SecretUnavailableError, match="ITW_SECRET_ACME_PLANT_"):
        read_secret("ITW_SECRET_TEST_ONE", "acme-plant")
    monkeypatch.setenv("ITW_SECRET_ACME_PLANT_BROKER", "theirs")
    assert read_secret("ITW_SECRET_ACME_PLANT_BROKER", "acme-plant") == "theirs"
    assert org_secret_prefix("acme-plant") == "ITW_SECRET_ACME_PLANT_"
    with pytest.raises(SecretUnavailableError):
        read_secret("ITW_SECRET_ACME_PLANT_", "acme-plant")
    assert redact("auth failed for s3cret-value", "s3cret-value") == "auth failed for ***"


def test_webhook_secrets_are_derived_per_endpoint_and_version() -> None:
    a = webhook_secret(INTEGRATION, 1)
    assert a.startswith("whsec_") and a == webhook_secret(INTEGRATION, 1)
    assert a != webhook_secret(INTEGRATION, 2)
    assert a != webhook_secret(uuid.uuid4(), 1)


# --- webhook signatures and targets -------------------------------------------------------


def test_webhook_signature_verifies_and_detects_tampering_and_replay() -> None:
    body = b'{"type":"incident.created"}'
    now = int(time.time())
    header = webhooks.sign("whsec_test", now, body)
    assert webhooks.verify_signature("whsec_test", header, body)
    assert not webhooks.verify_signature("whsec_other", header, body)
    assert not webhooks.verify_signature("whsec_test", header, body + b" ")
    old = webhooks.sign("whsec_test", now - 3_600, body)
    assert not webhooks.verify_signature("whsec_test", old, body)
    assert not webhooks.verify_signature("whsec_test", "garbage", body)


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/hook",
        "https://10.1.2.3/hook",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/hook",
        "https://[::ffff:192.168.1.1]/hook",
        "https://0.0.0.0/hook",
    ],
)
async def test_webhook_targets_on_private_addresses_are_refused(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setattr(get_settings(), "webhook_allow_private_targets", False)
    with pytest.raises(webhooks.TargetError, match="private or reserved"):
        await webhooks.check_target(url)


async def test_webhook_targets_need_https_and_no_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "webhook_allow_private_targets", False)
    with pytest.raises(webhooks.TargetError, match="https"):
        await webhooks.check_target("http://8.8.8.8/hook")
    with pytest.raises(webhooks.TargetError, match="credentials"):
        await webhooks.check_target("https://user:pw@8.8.8.8/hook")
    await webhooks.check_target("https://8.8.8.8/hook")  # a public literal passes


# --- weather ------------------------------------------------------------------------------

OPEN_METEO = {
    "current": {
        "time": 1_764_590_400,
        "temperature_2m": 28.4,
        "relative_humidity_2m": 71,
        "surface_pressure": 1008.2,
        "wind_speed_10m": 3.1,
        "precipitation": 0.0,
    }
}


def test_weather_responses_are_stored_as_returned_and_gaps_stay_empty() -> None:
    obs = parse_open_meteo(OPEN_METEO)
    assert obs.temperature_c == 28.4 and obs.relative_humidity_pct == 71
    assert obs.observed_at == datetime.fromtimestamp(1_764_590_400, UTC)
    partial = parse_open_meteo({"current": {"time": 1_764_590_400, "temperature_2m": 20}})
    assert partial.pressure_hpa is None and partial.wind_speed_ms is None
    owm = parse_openweathermap(
        {"dt": 1_764_590_400, "main": {"temp": 25, "humidity": 60, "pressure": 1012}}
    )
    assert owm.precipitation_mm is None and owm.pressure_hpa == 1012
    with pytest.raises(WeatherError):
        parse_open_meteo({"current": {}})
    with pytest.raises(WeatherError, match="invalid value"):
        parse_open_meteo({"current": {"time": 1, "temperature_2m": "warm"}})


@pytest.mark.simulated_external
async def test_openweathermap_without_a_key_makes_no_request() -> None:
    calls: list[httpx.Request] = []

    def provider(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(provider)
    cfg = WeatherConfig(provider="openweathermap", latitude=13.08, longitude=80.27)
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(SecretUnavailableError):
            await fetch_observation(client, cfg, None)
    assert calls == []


@pytest.mark.simulated_external
async def test_weather_provider_errors_never_leak_the_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("appid") == "k-123":
            return httpx.Response(401, json={"message": "Invalid API key k-123"})
        return httpx.Response(500)

    cfg = WeatherConfig(provider="openweathermap", latitude=13.08, longitude=80.27)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(WeatherError) as err:
            await fetch_observation(client, cfg, "k-123")
    assert "k-123" not in str(err.value) and "rejected" in str(err.value)


# --- connector retries --------------------------------------------------------------------


class FlakyConnector(Connector):
    """A simulated external system that fails twice, then stays connected."""

    min_backoff_s = 0.01
    max_backoff_s = 0.02

    def __init__(self, ctx: ConnectorContext) -> None:
        super().__init__(ctx)
        self.attempts = 0
        self.up = asyncio.Event()

    async def session(self) -> None:
        self.attempts += 1
        if self.attempts <= 2:
            raise ConnectionRefusedError(f"refused (attempt {self.attempts}) password=pw-xyz")
        self.set_connected(True)
        self.up.set()
        await asyncio.Event().wait()

    async def test(self) -> ProbeResult:
        return ProbeResult(True, "ok")


@pytest.mark.simulated_external
async def test_connector_retries_with_backoff_and_reports_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ITW_SECRET_FLAKY", "pw-xyz")
    registry = MachineRegistry()
    ctx = ConnectorContext(
        integration_id=INTEGRATION,
        name="flaky",
        kind=IntegrationKind.SIMULATED,
        organization_id=uuid.uuid4(),
        organization_slug=get_settings().platform_org_slug,
        site_id=uuid.uuid4(),
        site_code="S1",
        secret_env="ITW_SECRET_FLAKY",  # noqa: S106 - a variable name
        config=None,
        ingest=IngestService(registry, Hub()),
        registry=registry,
    )
    connector = FlakyConnector(ctx)
    assert connector.status() == (IntegrationStatus.CONNECTING, None)
    task = asyncio.create_task(connector.run())
    try:
        async with asyncio.timeout(2):
            await connector.up.wait()
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert connector.attempts == 3 and connector.counters["retries"] == 2
    assert connector.counters["connects"] == 1
    # The last error is kept but scrubbed of the credential.
    assert connector.last_error is not None and "pw-xyz" not in connector.last_error
    assert "***" in connector.last_error
    status, _ = connector.status()
    assert status is IntegrationStatus.DEGRADED  # connected, error newer than any success
    connector.note_success()
    assert connector.status() == (IntegrationStatus.CONNECTED, None)
    kinds = [e.kind for e in connector.events]
    assert kinds.count("connection") == 2 and "connected" in kinds
