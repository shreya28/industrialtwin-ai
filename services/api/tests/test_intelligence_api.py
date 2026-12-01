"""Milestone 5 API: anomaly episodes, drift events and model versions.

The episode and drift logic is driven with constructed assessments (deterministic); one
test runs the real cycle with a model trained in the session.
"""

import shutil
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from httpx import AsyncClient
from industrialtwin_ml import registry
from industrialtwin_ml.predict import AnomalyResult, Forecast, Prediction, Predictor, find_bundle

from app.ml.intelligence import IntelligenceService, MachineCycle
from app.telemetry.hub import Hub
from app.telemetry.runtime import TelemetryRuntime
from tests.telemetry_helpers import NORMAL, message, register_test_fleet, topic


def _assessment(
    severity: str = "normal",
    status: str = "known_operating",
    score: float = 0.4,
    alert: bool = False,
) -> AnomalyResult:
    return AnomalyResult(
        model_version="test",
        window_end=datetime.now(UTC).isoformat(),
        severity=severity,
        status=status,
        category="vibration" if severity != "normal" else "none",
        alert=alert,
        reasons=["test"],
        votes={
            "warning": 2 if severity != "normal" else 0,
            "critical": 2 if severity == "critical" else 0,
        },
        scores={"isolation_forest": {"score": score, "warning": 0.6, "critical": 0.7}},
        contributions=[{"sensor": "vibration_mm_s", "share": 1.0}] if severity != "normal" else [],
        residuals={"vibration_mm_s": 3.0},
        guard={"outside": status == "uncertain", "detectors": {}},
        novelty=None,
        data_completeness=1.0,
    )


def _prediction(window_end: datetime, temp15: float, degradation: float = 0.1) -> Prediction:
    f = [Forecast(h, temp15, temp15 - 1, temp15 + 1) for h in (15, 30, 60)]
    return Prediction(
        model_version="test",
        window_end=window_end.isoformat(),
        temperature=f,
        vibration=f,
        degradation=degradation,
        failure_risk=0.1,
        failure_risk_level="low",
        rul_hours=None,
        rul_capped=False,
        confidence="high",
        data_completeness=1.0,
        out_of_range_features=0.0,
    )


async def _machine(runtime: TelemetryRuntime, tag: str = "PMP-1") -> Any:
    await register_test_fleet()
    await runtime.registry.refresh()
    return next(m for m in runtime.registry.all() if m.machine_id == tag)


async def test_episode_opens_escalates_and_closes(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    machine = await _machine(fresh_runtime)
    svc = IntelligenceService(Hub())
    fresh_runtime.predictions.intelligence = svc
    frame = pd.DataFrame()
    t0 = datetime.now(UTC) - timedelta(
        minutes=10
    )  # in the past: real episodes never start ahead of now
    for i, a in enumerate(
        [
            _assessment(),
            _assessment("warning", "known_fault"),
            _assessment("critical", "unseen_pattern", alert=True),
            _assessment("warning", "known_fault"),
            _assessment(),
        ]
    ):
        await svc.process(
            t0 + timedelta(minutes=i), [MachineCycle(machine, frame, None, a)], "test"
        )

    episodes = (await db_client.get("/api/v1/anomalies")).json()
    assert len(episodes) == 1
    ep = episodes[0]
    assert ep["machine_tag"] == "PMP-1"
    assert (ep["severity"], ep["status"], ep["alert"]) == ("critical", "unseen_pattern", True)
    assert ep["assessments"] == 3 and ep["ended_at"] is not None  # closed by the normal minute

    summary = (await db_client.get("/api/v1/anomalies/summary")).json()
    assert (
        summary["total"],
        summary["critical"],
        summary["alerts"],
        summary["unseen_patterns"],
    ) == (1, 1, 1, 1)
    assert summary["unusual_machines"] == []  # closed
    assert sum(b["critical"] for b in summary["timeline"]) == 1
    assert "not what caused" in summary["contribution_note"]

    latest = (await db_client.get("/api/v1/anomalies/latest")).json()
    assert [a["machine_tag"] for a in latest] == ["PMP-1"] and latest[0]["severity"] == "normal"
    per_machine = (await db_client.get(f"/api/v1/machines/{machine.asset_id}/anomalies")).json()
    assert len(per_machine["episodes"]) == 1 and per_machine["latest"]["machine_tag"] == "PMP-1"
    assert (await db_client.get(f"/api/v1/machines/{uuid.uuid4()}/anomalies")).status_code == 404
    filtered = (await db_client.get("/api/v1/anomalies", params={"severity": "warning"})).json()
    assert filtered == []


async def test_stale_open_episodes_are_closed_at_startup(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    machine = await _machine(fresh_runtime)
    svc = IntelligenceService(Hub())
    await svc.process(
        datetime.now(UTC),
        [MachineCycle(machine, pd.DataFrame(), None, _assessment("warning", "known_fault"))],
        "test",
    )
    assert len(await svc.open_episode_ids()) == 1
    await IntelligenceService(Hub()).close_stale_episodes()  # a new process starting
    assert await svc.open_episode_ids() == []


async def test_adwin_streams_raise_drift_events(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    """Prediction error, anomaly score and (simulation-only) concept drift streams."""
    machine = await _machine(fresh_runtime)
    svc = IntelligenceService(Hub())
    rng = np.random.default_rng(0)
    # Recent enough to fall inside the API's query window whatever day the test runs.
    start = pd.Timestamp.now(tz="UTC").floor("1min") - pd.Timedelta(days=2)
    minutes = 260
    index = pd.date_range(start, periods=minutes, freq="1min")
    actual = 60 + rng.normal(0, 0.2, minutes)
    actual[200:] += 6  # forecasts stay at 60, reality moves: forecast error jumps
    health = np.full(minutes, 0.9)
    health[200:] = 0.6  # truth changes while the model keeps saying degradation 0.1
    frame = pd.DataFrame({"temperature_c": actual, "sim_health": health}, index=index)
    for i in range(minutes):
        now = (index[i] + pd.Timedelta(seconds=30)).to_pydatetime()
        visible = frame.iloc[: i + 1]
        score = 0.4 + rng.normal(0, 0.01) + (0.3 if i >= 200 else 0)
        cycle = MachineCycle(
            machine,
            visible,
            _prediction(index[i].to_pydatetime(), 60.0),
            _assessment(score=score),
        )
        await svc.process(now, [cycle], "test")
    events = (await db_client.get("/api/v1/drift/events", params={"hours": 24 * 30})).json()
    kinds = {e["kind"] for e in events}
    assert {"prediction_error", "sensor_behaviour", "concept_drift"} <= kinds
    concept = next(e for e in events if e["kind"] == "concept_drift")
    assert "simulation only" in concept["details"]["note"]
    assert concept["recommendation"] and concept["method"] == "adwin"
    assert all(e["machine_tag"] == "PMP-1" for e in events)


async def test_cycle_assesses_ingested_readings(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime, model_dir: Path
) -> None:
    """Real cycle: the trained bundle's anomaly layer assesses readings ingested through the
    pipeline, alongside the M4 prediction."""
    fresh_runtime.predictions.model_dir = model_dir
    await register_test_fleet()
    rng = np.random.default_rng(0)
    end = datetime.now(UTC)
    for i in range(90, 0, -1):
        values: dict[str, Any] = {k: v * (1 + rng.normal(0, 0.01)) for k, v in NORMAL.items()}
        await fresh_runtime.ingest.handle_message(
            topic("PMP-1"), message(at=end - timedelta(minutes=i - 1), **values)
        )
    await fresh_runtime.ingest.drain()
    run = await db_client.post("/api/v1/predictions/run")
    assert run.status_code == 200 and run.json()["predicted"] == 1
    latest = (await db_client.get("/api/v1/anomalies/latest")).json()
    assert [a["machine_tag"] for a in latest] == ["PMP-1"]
    a = latest[0]
    assert a["severity"] in ("normal", "warning", "critical")
    assert a["status"] in ("known_operating", "known_fault", "unseen_pattern", "uncertain")
    assert set(a["scores"]) == {"isolation_forest", "mahalanobis", "autoencoder"}
    summary = (await db_client.get("/api/v1/anomalies/summary")).json()
    assert summary["layer_available"] is True


async def test_feature_drift_check_on_normal_operation(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime, model_dir: Path
) -> None:
    """PSI + KS against the machine's own normal training operation: a steady machine does
    not drift; the same machine at a new operating point does (operating-profile drift)."""
    from industrialtwin_ml.synthetic import LIMITS, make_life

    from app.telemetry.registry import MachineInfo
    from app.telemetry.state import Limit

    registered = await _machine(fresh_runtime)
    machine = MachineInfo(
        asset_id=registered.asset_id,
        factory_id=registered.factory_id,
        machine_id="PMP-1",  # the bundle's training machine: its own references apply
        name=registered.name,
        machine_type="pump",
        limits={m: Limit(**v) for m, v in LIMITS.items()},
    )
    predictor = Predictor.load(find_bundle(model_dir))
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    steady = make_life(
        np.random.default_rng(7), pd.Timestamp(now) - pd.Timedelta(minutes=359), 360, rate=0.0
    )
    frame = steady.drop(columns=["sim_health", "sim_scenario"])

    svc = IntelligenceService(Hub())
    svc._frames[machine.asset_id] = (machine, frame)
    assert await svc.check_drift(now, predictor) == []

    # The machine now runs steadily at ~45 % load (training: ~60-80 %), and its sensors follow
    # the load exactly as before: normal behaviour at a new operating point. The detectors stay
    # quiet (load-conditioned); the operating-profile check reports the change.
    rng = np.random.default_rng(8)
    util = np.clip(0.45 + rng.normal(0, 0.02, len(frame)), 0, 1)
    profile = frame.copy()
    profile["utilization_pct"] = util * 100
    profile["temperature_c"] = 60 + 15 * util + rng.normal(0, 0.4, len(frame))
    profile["current_a"] = 25 + 10 * util + rng.normal(0, 0.3, len(frame))
    profile["power_kw"] = 12 + 5 * util + rng.normal(0, 0.15, len(frame))
    svc = IntelligenceService(Hub())
    svc._frames[machine.asset_id] = (machine, profile)
    events = await svc.check_drift(now, predictor)
    kinds = [e.kind for e in events]
    assert "operating_profile" in kinds, kinds
    ev = next(e for e in events if e.kind == "operating_profile")
    assert ev.feature in ("utilization_pct", "power_kw") and ev.p_value is not None
    assert ev.details["reference"] == "machine"
    stored = (await db_client.get("/api/v1/drift/events")).json()
    assert "operating_profile" in [e["kind"] for e in stored]


async def test_model_registry_endpoints(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime, model_dir: Path, tmp_path: Path
) -> None:
    models = tmp_path / "models"
    shutil.copytree(model_dir, models)
    fresh_runtime.predictions.model_dir = models
    champion = (models / "LATEST").read_text().strip()

    reg = (await db_client.get("/api/v1/models")).json()
    assert reg["champion"] == champion and reg["served"] == champion
    assert any("never served automatically" in r for r in reg["rules"])

    body = {"reason": "test"}
    assert (await db_client.post("/api/v1/models/nope/promote", json=body)).status_code == 409
    assert (await db_client.post("/api/v1/models/rollback", json=body)).status_code == 409

    # A rejected candidate cannot be promoted; a passing one can, then be rolled back.
    for version, passed in (("rejected-1", False), ("candidate-1", True)):
        shutil.copytree(models / champion, models / version)
        registry.register_candidate(
            models,
            version,
            {"passed": passed, "gates": [{"name": "g", "passed": passed, "detail": ""}]},
        )
    r = await db_client.post("/api/v1/models/rejected-1/promote", json=body)
    assert r.status_code == 409 and "only candidates" in r.json()["detail"]
    r = await db_client.post("/api/v1/models/candidate-1/promote", json=body)
    assert r.status_code == 200
    assert r.json()["champion"] == "candidate-1"
    assert (models / "LATEST").read_text().strip() == "candidate-1"
    assert Predictor.load(find_bundle(models)) is not None
    r = await db_client.post("/api/v1/models/rollback", json={"reason": "regression seen"})
    assert r.status_code == 200 and r.json()["champion"] == champion
    actions = [h["action"] for h in r.json()["history"]]
    assert actions[:2] == ["rollback", "promote"]
    assert (
        await db_client.post("/api/v1/models/rollback", json={"reason": "x"})
    ).status_code == 422
