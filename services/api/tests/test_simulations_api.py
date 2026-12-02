"""Simulation lab endpoints (milestone 6): what-if, optimisation, recommendations, RL and
saved runs, on the simulator's real fleet nameplate data. Everything is simulated: the tests
also check that no command can reach the simulator or a machine."""

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from httpx import AsyncClient
from industrialtwin_common.fleet import load_fleet
from industrialtwin_ml.twin.control import NumpyPolicy, levers

from app.scripts.register_fleet import register
from app.telemetry.runtime import TelemetryRuntime
from tests.telemetry_helpers import message, topic

FLEET_FILE = Path(__file__).resolve().parents[2] / "simulator" / "fleet.json"
FLEET = load_fleet(FLEET_FILE)
FACTORY = FLEET.factory_id


@pytest.fixture
def twin_runtime(fresh_runtime: TelemetryRuntime, tmp_path: Path) -> TelemetryRuntime:
    fresh_runtime.twin.fleet_file = str(FLEET_FILE)
    fresh_runtime.predictions.model_dir = tmp_path  # no trained model: alarm-proximity risk

    async def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the simulation lab must never send a command")

    fresh_runtime.simulator.send = forbidden  # type: ignore[method-assign]
    return fresh_runtime


async def _machines(c: AsyncClient) -> dict[str, str]:
    await register(FLEET)
    body = (await c.get("/api/v1/machines", params={"limit": 100})).json()
    return {m["machine_id"]: m["id"] for m in body["items"]}


async def test_without_fleet_file_is_503(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    fresh_runtime.twin.fleet_file = None
    ids = await _machines(db_client)
    resp = await db_client.get(f"/api/v1/simulations/machines/{ids['PMP-101']}/parameters")
    assert resp.status_code == 503 and "FLEET_FILE" in resp.json()["detail"]


async def test_parameters_use_latest_reading_and_nameplate(
    db_client: AsyncClient, twin_runtime: TelemetryRuntime
) -> None:
    ids = await _machines(db_client)
    # No reading yet: the nameplate operating profile.
    body = (await db_client.get(f"/api/v1/simulations/machines/{ids['CMP-302']}/parameters")).json()
    assert body["simulated"] is True and body["physical_control"] == "disabled"
    assert body["context"]["current_source"] == "nameplate"
    assert body["context"]["health_source"] == "nameplate"
    assert body["controls"]["levers"] == ["load", "speed"]
    assert body["rl_policy_available"] is False and body["model_available"] is False

    await twin_runtime.ingest.handle_message(
        topic("CMP-302", FACTORY), message("CMP-302", factory=FACTORY, utilization_pct=64.0)
    )
    await twin_runtime.ingest.drain()
    body = (await db_client.get(f"/api/v1/simulations/machines/{ids['CMP-302']}/parameters")).json()
    assert body["context"]["current_source"] == "latest reading"
    assert body["context"]["current"]["load_pct"] == 64.0
    # Fixed-speed machine: no speed control offered.
    gbx = (await db_client.get(f"/api/v1/simulations/machines/{ids['GBX-501']}/parameters")).json()
    assert gbx["controls"]["speed_pct"] is None and gbx["controls"]["levers"] == ["load"]


async def test_what_if_compares_and_saves(
    db_client: AsyncClient, twin_runtime: TelemetryRuntime
) -> None:
    ids = await _machines(db_client)
    body = {
        "machine_id": ids["PMP-101"],
        "baseline": {"load_pct": 70},
        "modified": {"load_pct": 70, "speed_pct": 70},
        "horizon_min": 60,
        "save": True,
        "name": "Pump at 70 % speed",
    }
    resp = await db_client.post("/api/v1/simulations/what-if", json=body)
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert out["simulated"] is True and out["physical_control"] == "disabled"
    assert out["context"]["current_source"] == "request"
    result = out["result"]
    assert len(result["baseline"]["series"]) == len(result["modified"]["series"]) == 60
    # Lower pump speed: less power (affinity law) and lower speed.
    assert result["comparison"]["mean_power_kw"]["change"] < 0
    assert result["comparison"]["rpm_mean"]["change"] < 0
    assert "model_outlook" not in result  # no trained model loaded

    runs = (await db_client.get("/api/v1/simulations/runs")).json()
    assert [r["id"] for r in runs] == [out["run_id"]]
    assert runs[0]["kind"] == "what_if" and runs[0]["machine_tag"] == "PMP-101"
    assert runs[0]["headline"]["energy_kwh"]["change"] < 0
    saved = (await db_client.get(f"/api/v1/simulations/runs/{out['run_id']}")).json()
    assert saved["result"]["comparison"] == result["comparison"]
    assert saved["physical_control"] == "disabled"
    assert (await db_client.delete(f"/api/v1/simulations/runs/{out['run_id']}")).status_code == 204
    assert (await db_client.get(f"/api/v1/simulations/runs/{out['run_id']}")).status_code == 404


async def test_what_if_with_an_abnormal_condition(
    db_client: AsyncClient, twin_runtime: TelemetryRuntime
) -> None:
    ids = await _machines(db_client)
    resp = await db_client.post(
        "/api/v1/simulations/what-if",
        json={
            "machine_id": ids["MTR-201"],
            "modified": {"load_pct": 75},
            "baseline": {"load_pct": 75},
            "condition": {"scenario": "bearing_wear", "intensity": 1.5},
            "horizon_min": 60,
        },
    )
    assert resp.status_code == 200, resp.text
    cmp = resp.json()["result"]["comparison"]
    assert cmp["vibration_mm_s_mean"]["change"] > 0  # same point, injected bearing wear


async def test_invalid_parameters_are_422(
    db_client: AsyncClient, twin_runtime: TelemetryRuntime
) -> None:
    ids = await _machines(db_client)
    # Speed on a fixed-speed machine is refused by the twin...
    resp = await db_client.post(
        "/api/v1/simulations/what-if",
        json={"machine_id": ids["GBX-501"], "modified": {"load_pct": 60, "speed_pct": 80}},
    )
    assert resp.status_code == 422 and "fixed-speed" in resp.text
    # ...and out-of-range values by validation.
    resp = await db_client.post(
        "/api/v1/simulations/what-if",
        json={"machine_id": ids["GBX-501"], "modified": {"load_pct": 130}},
    )
    assert resp.status_code == 422
    resp = await db_client.post(
        "/api/v1/simulations/optimize",
        json={
            "machine_id": ids["GBX-501"],
            "weights": {"energy": 0, "health": 0, "efficiency": 0, "risk": 0},
        },
    )
    assert resp.status_code == 422


async def test_optimize_recommends_and_respects_constraints(
    db_client: AsyncClient, twin_runtime: TelemetryRuntime
) -> None:
    ids = await _machines(db_client)
    resp = await db_client.post(
        "/api/v1/simulations/optimize",
        json={"machine_id": ids["CMP-302"], "current": {"load_pct": 55}, "save": True},
    )
    assert resp.status_code == 200, resp.text
    out = resp.json()
    result = out["result"]
    assert result["status"] == "ok" and result["risk_source"] == "alarm-limit proximity"
    best = result["best"]
    assert best["feasible"] and best["output_pct"] >= out["demand_pct"] - 0.5
    for cand in result["pareto"]:
        assert cand["feasible"] and not cand["violations"]
    rec = out["recommendations"][0]
    assert rec["simulated"] is True and rec["why"]
    if result["recommend_change"]:
        assert rec["kind"] == "optimize" and rec["actions"]
        assert (
            rec["expected"]["energy_kw"]["recommended"] <= rec["expected"]["energy_kw"]["current"]
        )
    runs = (
        await db_client.get("/api/v1/simulations/runs", params={"machine_id": ids["CMP-302"]})
    ).json()
    assert runs[0]["kind"] == "optimization" and runs[0]["id"] == out["run_id"]

    # Demand the machine cannot meet: a constraint recommendation, not a crash.
    resp = await db_client.post(
        "/api/v1/simulations/optimize",
        json={"machine_id": ids["GBX-501"], "demand_pct": 100, "current": {"load_pct": 60}},
    )
    out = resp.json()
    if out["result"]["status"] == "infeasible":
        assert out["recommendations"][0]["kind"] == "constraint"


async def test_machine_recommendations(
    db_client: AsyncClient, twin_runtime: TelemetryRuntime
) -> None:
    ids = await _machines(db_client)
    resp = await db_client.get(f"/api/v1/simulations/machines/{ids['FAN-402']}/recommendations")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["physical_control"] == "disabled" and body["items"]
    assert body["items"][0]["kind"] in {"keep", "optimize", "constraint"}


async def test_rl_report_and_episode(
    db_client: AsyncClient, twin_runtime: TelemetryRuntime, tmp_path: Path
) -> None:
    ids = await _machines(db_client)
    url = f"/api/v1/simulations/machines/{ids['CMP-302']}/rl"
    assert (await db_client.get(url)).status_code == 404

    # A policy file in the shape rl.export_policy writes (random weights: this tests the
    # serving path, not the agent's quality, which ml/tests covers).
    spec = next(m for m in FLEET.machines if m.machine_id == "CMP-302")
    rng = np.random.default_rng(0)
    target = tmp_path / "rl" / "CMP-302"
    target.mkdir(parents=True)
    NumpyPolicy(
        [
            rng.normal(0, 0.3, (8, 9)).astype(np.float32),
            rng.normal(0, 0.3, (len(levers(spec)), 8)).astype(np.float32),
        ],
        [np.zeros(8, np.float32), np.zeros(len(levers(spec)), np.float32)],
    ).save(target / "policy.npz")
    (target / "report.json").write_text('{"machine_id": "CMP-302", "simulated": true}')

    body = (await db_client.get(url)).json()
    assert body["report"]["machine_id"] == "CMP-302" and body["simulated"] is True
    resp = await db_client.post(f"{url}/episode", params={"seed": 3})
    assert resp.status_code == 200, resp.text
    runs = resp.json()["report"]["runs"]
    assert set(runs) == {"rl", "demand_following", "nominal"}
    assert len(runs["rl"]["trace"]) == 96
    # Same simulated shift for all three controllers.
    demand = [r["demand"] for r in runs["rl"]["trace"]]
    assert demand == [r["demand"] for r in runs["nominal"]["trace"]]
