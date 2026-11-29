"""Predictive-maintenance endpoints, run against a small model actually trained in the test
session (Random Forest on synthetic histories) and readings ingested through the pipeline."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from httpx import AsyncClient
from industrialtwin_ml.data import load_histories
from industrialtwin_ml.synthetic import make_history
from industrialtwin_ml.train import save, train
from sqlalchemy import create_engine

from app.telemetry.runtime import TelemetryRuntime
from tests.telemetry_helpers import FACTORY, NORMAL, message, register_test_fleet, topic


@pytest.fixture(scope="session")
def model_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    histories = [
        make_history("PMP-1", "pump", 1),
        make_history("FAN-1", "fan", 2),
        make_history("GBX-1", "gearbox", 3),
    ]
    out = tmp_path_factory.mktemp("models")
    save(train(histories, algorithms=("random_forest",), stride=15), out)
    return out


async def _ingest_minutes(
    runtime: TelemetryRuntime, minutes: int, *, machine: str = "PMP-1", end_ago_min: float = 0
) -> None:
    rng = np.random.default_rng(0)
    end = datetime.now(UTC) - timedelta(minutes=end_ago_min)
    for i in range(minutes, 0, -1):
        noisy: dict[str, Any] = {k: v * (1 + rng.normal(0, 0.01)) for k, v in NORMAL.items()}
        at = end - timedelta(minutes=i - 1)
        await runtime.ingest.handle_message(topic(machine), message(machine, at=at, **noisy))
    await runtime.ingest.drain()


async def test_model_info_without_and_with_a_model(
    client: AsyncClient, fresh_runtime: TelemetryRuntime, model_dir: Path, tmp_path: Path
) -> None:
    fresh_runtime.predictions.model_dir = tmp_path  # empty
    body = (await client.get("/api/v1/models/current")).json()
    assert body["available"] is False and body["detail"]
    assert "synthetic" in body["evaluation_note"]

    fresh_runtime.predictions.model_dir = model_dir
    body = (await client.get("/api/v1/models/current")).json()
    assert body["available"] is True and body["version"]
    tasks = body["metadata"]["tasks"]
    assert set(tasks) == {
        "forecast_temperature",
        "forecast_vibration",
        "degradation",
        "rul",
        "failure_risk",
    }
    assert "model" not in tasks["degradation"]  # fitted estimators are never serialised
    assert {"random_forest", "baseline_mean", "selected"} <= set(tasks["degradation"]["test"])
    assert {"precision", "recall", "f1", "roc_auc"} <= set(
        tasks["failure_risk"]["test"]["selected"]
    )


async def test_run_without_model_is_503(
    client: AsyncClient, fresh_runtime: TelemetryRuntime, tmp_path: Path
) -> None:
    fresh_runtime.predictions.model_dir = tmp_path
    resp = await client.post("/api/v1/predictions/run")
    assert resp.status_code == 503


async def test_predictions_end_to_end(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime, model_dir: Path
) -> None:
    fresh_runtime.predictions.model_dir = model_dir
    await register_test_fleet()
    await _ingest_minutes(fresh_runtime, 45)  # PMP-1 only; FAN-1 never reports

    with fresh_runtime.hub.subscribe() as sub:
        resp = await db_client.post("/api/v1/predictions/run")
        assert resp.status_code == 200, resp.text
        events = [json.loads(sub.queue.get_nowait()) for _ in range(sub.queue.qsize())]
    run = resp.json()
    # WebSocket clients get exactly the REST representation.
    assert [e for e in events if e["type"] == "predictions"] == [
        {"type": "predictions", "items": run["items"]}
    ]
    assert run["predicted"] == 1
    pred = run["items"][0]
    assert pred["machine_tag"] == "PMP-1"
    assert 0 <= pred["failure_risk"] <= 1 and 0 <= pred["degradation"] <= 1
    assert pred["failure_risk_level"] in {"low", "elevated", "high"}
    assert [f["horizon_min"] for f in pred["temperature_forecast"]] == [15, 30, 60]
    for f in pred["temperature_forecast"] + pred["vibration_forecast"]:
        # 80 % band from validation residuals: where the actual value is expected to fall.
        assert f["low"] <= f["high"]
    # Forecast in physical units, near the steady readings (55 °C).
    assert 40 < pred["temperature_forecast"][0]["value"] < 70

    latest = (await db_client.get("/api/v1/predictions/latest")).json()
    assert [p["machine_tag"] for p in latest] == ["PMP-1"]
    assert (
        await db_client.get("/api/v1/predictions/latest", params={"factory_id": "NOPE"})
    ).json() == []

    machine_id = pred["machine_id"]
    history = (await db_client.get(f"/api/v1/machines/{machine_id}/predictions")).json()
    assert [p["id"] for p in history] == [pred["id"]]

    health = (await db_client.get(f"/api/v1/machines/{machine_id}/health")).json()
    assert health["status"] in {"healthy", "watch", "maintenance_soon", "maintenance_now"}
    assert health["health_score"] == pytest.approx(100 * (1 - pred["degradation"]), abs=0.1)
    assert health["summary"] and health["stale"] is False

    risk = (await db_client.get(f"/api/v1/machines/{machine_id}/failure-risk")).json()
    assert risk["score"] == pred["failure_risk"]
    assert risk["horizon_hours"] == 24 and risk["decision_threshold"] is not None
    assert risk["early_warning_threshold"] <= risk["decision_threshold"]

    machines = {
        m["machine_id"]: m["id"] for m in (await db_client.get("/api/v1/machines")).json()["items"]
    }
    assert (await db_client.get(f"/api/v1/machines/{machines['FAN-1']}/health")).status_code == 404
    unknown = "00000000-0000-0000-0000-000000000000"
    assert (await db_client.get(f"/api/v1/machines/{unknown}/failure-risk")).status_code == 404


async def test_short_or_stale_history_is_not_predicted(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime, model_dir: Path
) -> None:
    fresh_runtime.predictions.model_dir = model_dir
    await register_test_fleet()
    await _ingest_minutes(fresh_runtime, 45, end_ago_min=20)  # enough history, but stale
    await _ingest_minutes(fresh_runtime, 10, machine="FAN-1")  # fresh, but < 30 min
    assert (await db_client.post("/api/v1/predictions/run")).json()["predicted"] == 0

    await _ingest_minutes(fresh_runtime, 10)  # PMP-1 reports again after a 10-min gap
    run = (await db_client.post("/api/v1/predictions/run")).json()
    assert [p["machine_tag"] for p in run["items"]] == ["PMP-1"]
    assert run["items"][0]["data_completeness"] < 1  # the gap is visible, not hidden


async def test_training_loader_reads_the_api_schema(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    """The ML loader's SQL runs against the real schema (regression: untyped NULL parameter)."""
    await register_test_fleet()
    await _ingest_minutes(fresh_runtime, 5)
    url = os.environ["DATABASE_URL"].replace("+asyncpg", "+psycopg")
    engine = create_engine(url)
    try:
        histories = {h.machine_id: h for h in load_histories(engine, FACTORY)}
        assert set(histories) == {"PMP-1", "FAN-1"}
        assert len(histories["PMP-1"].readings) == 5 and histories["FAN-1"].readings.empty
        assert histories["PMP-1"].limits["temperature_c"]["warn_high"] == 70
        assert histories["PMP-1"].machine_type == "pump"
        assert {h.machine_id for h in load_histories(engine)} >= {"PMP-1", "FAN-1"}
        assert load_histories(engine, "NOPE") == []
    finally:
        engine.dispose()


async def test_history_is_averaged_per_minute_in_sql_like_training(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    """The service reads minute means from SQL; they must equal what training computes."""
    import pandas as pd
    from industrialtwin_ml.config import METRICS
    from industrialtwin_ml.data import to_minutely

    await register_test_fleet()
    rng = np.random.default_rng(1)
    end = datetime.now(UTC).replace(second=0, microsecond=0)
    raw = []
    for s in range(180, 0, -1):  # three minutes at 1 Hz
        at = end - timedelta(seconds=s)
        values: dict[str, Any] = {k: v * (1 + rng.normal(0, 0.02)) for k, v in NORMAL.items()}
        raw.append({"time": at, **values})
        await fresh_runtime.ingest.handle_message(topic("PMP-1"), message(at=at, **values))
    await fresh_runtime.ingest.drain()
    machine = next(m for m in fresh_runtime.registry.all() if m.machine_id == "PMP-1")

    got = await fresh_runtime.predictions._recent(machine.asset_id, end, timedelta(minutes=10))
    expected = to_minutely(pd.DataFrame(raw).set_index("time"))[list(METRICS)]
    expected.index = pd.to_datetime(expected.index, utc=True)
    pd.testing.assert_frame_equal(got, expected, check_freq=False, check_names=False, rtol=1e-5)
