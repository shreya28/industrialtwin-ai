"""Milestone 5: model version history, gated promotion, rollback, champion/challenger."""

import json
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from industrialtwin_ml import registry
from industrialtwin_ml.adapt import compare, train_and_register, validate_new_data
from industrialtwin_ml.data import MachineHistory
from industrialtwin_ml.dataset import build_lives
from industrialtwin_ml.synthetic import make_history
from industrialtwin_ml.train import save, train

KNOWN = ("overheating", "pressure_drop", "power_surge", "bearing_wear")


def _histories(lives: int) -> list[MachineHistory]:
    return [
        make_history(f"PMP-{i}", "pump", seed=i, lives=lives, faults=KNOWN, faults_per_life=3)
        for i in (1, 2)
    ]


def _fake_version(model_dir: Path, version: str) -> None:
    (model_dir / version).mkdir(parents=True)
    (model_dir / version / "metrics.json").write_text(
        json.dumps({"schema": 4, "dataset": {"time_range": ["a", "b"]}, "tasks": {}})
    )


def _passing(passed: bool = True) -> dict[str, Any]:
    return {"passed": passed, "gates": [{"name": "x", "passed": passed, "detail": ""}]}


def test_m4_directory_is_adopted_without_rewriting_it(tmp_path: Path) -> None:
    _fake_version(tmp_path, "v1")
    (tmp_path / "LATEST").write_text("v1\n")
    reg = registry.load(tmp_path)
    assert reg["champion"] == "v1" and reg["versions"]["v1"]["status"] == "champion"
    assert not (tmp_path / "registry.json").exists()  # loading never writes


def test_candidate_is_never_served_and_failed_candidate_cannot_be_promoted(tmp_path: Path) -> None:
    _fake_version(tmp_path, "v1")
    registry.register_initial(tmp_path, "v1", "first")
    _fake_version(tmp_path, "v2")
    registry.register_candidate(tmp_path, "v2", _passing(False))
    assert (tmp_path / "LATEST").read_text().strip() == "v1"
    assert registry.load(tmp_path)["versions"]["v2"]["status"] == "rejected"
    with pytest.raises(registry.RegistryError, match="only candidates"):
        registry.promote(tmp_path, "v2", "try")
    assert (tmp_path / "LATEST").read_text().strip() == "v1"


def test_promote_then_rollback(tmp_path: Path) -> None:
    _fake_version(tmp_path, "v1")
    registry.register_initial(tmp_path, "v1", "first")
    _fake_version(tmp_path, "v2")
    registry.register_candidate(tmp_path, "v2", _passing(True))
    registry.promote(tmp_path, "v2", "better on new lives")
    reg = registry.load(tmp_path)
    assert reg["champion"] == "v2" and (tmp_path / "LATEST").read_text().strip() == "v2"
    assert reg["versions"]["v1"]["status"] == "retired"
    registry.rollback(tmp_path, "regression seen in production")
    reg = registry.load(tmp_path)
    assert reg["champion"] == "v1" and (tmp_path / "LATEST").read_text().strip() == "v1"
    assert reg["versions"]["v2"]["status"] == "rolled_back"
    assert [h["action"] for h in reg["history"]] == ["initial", "promote", "rollback"]
    with pytest.raises(registry.RegistryError, match="nothing to roll back"):
        registry.rollback(tmp_path, "again")


def test_second_initial_model_is_refused(tmp_path: Path) -> None:
    _fake_version(tmp_path, "v1")
    registry.register_initial(tmp_path, "v1", "first")
    with pytest.raises(registry.RegistryError, match="champion exists"):
        registry.register_initial(tmp_path, "v1", "again")


def test_new_data_validation() -> None:
    histories = _histories(lives=6)
    checks = {c["name"]: c for c in validate_new_data(histories, build_lives(histories), None)}
    assert checks["enough_lives"]["passed"] and checks["features_valid"]["passed"]
    few = _histories(lives=2)
    checks = {c["name"]: c for c in validate_new_data(few, build_lives(few), None)}
    assert not checks["enough_lives"]["passed"]


def test_champion_challenger_on_unseen_lives(tmp_path: Path) -> None:
    """First training -> champion. More data later -> candidate evaluated on lives neither
    model saw; it is recorded, gated, and not served until promoted."""
    old = _histories(lives=6)
    first = train_and_register(old, tmp_path, algorithms=("random_forest",), stride=15)
    assert first["action"] == "initial"
    champion = first["version"]
    # Same machines, more lives later in time (seeded differently -> different lives).
    newer = [
        MachineHistory(
            h.asset_id,
            h.factory_id,
            h.machine_id,
            h.machine_type,
            h.limits,
            pd.concat(
                [
                    h.readings,
                    make_history(
                        h.machine_id, h.machine_type, seed=50 + i, lives=6, faults=KNOWN
                    ).readings.pipe(lambda r: r.set_axis(r.index + pd.Timedelta(days=30))),
                ]
            ),
        )
        for i, h in enumerate(old)
    ]
    result = train_and_register(
        newer, tmp_path, algorithms=("random_forest",), stride=15, trigger="test"
    )
    assert result["action"] == "candidate"
    gates = {g["name"]: g for g in result["gates"]}
    assert gates["enough_new_evidence"]["passed"], gates["enough_new_evidence"]
    assert result["evaluation_set"]["lives"] >= 3
    assert {"no_regression_degradation", "failure_risk_ranking"} <= set(gates)
    assert result["champion"]["version"] == champion
    assert (tmp_path / "LATEST").read_text().strip() == champion  # not served
    reg = registry.load(tmp_path)
    assert reg["versions"][result["version"]]["status"] in ("candidate", "rejected")
    assert reg["versions"][result["version"]]["gates"]["passed"] == result["passed"]


def test_a_worse_candidate_fails_its_gates(tmp_path: Path) -> None:
    histories = _histories(lives=6)
    champion = train(histories, algorithms=("random_forest",), stride=15)
    worse = train(histories, algorithms=("random_forest",), stride=15)
    # Sabotage the candidate: a degradation model that always answers "new machine".
    from sklearn.dummy import DummyRegressor

    worse["tasks"]["degradation"]["model"] = DummyRegressor(strategy="constant", constant=0.0).fit(
        [[0]], [0]
    )
    worse["tasks"]["degradation"]["columns"] = worse["tasks"]["degradation"]["columns"][:1]
    lives = build_lives(histories)
    # Evaluate on the champion's own test lives (pretend the champion's data ended earlier).
    champion["dataset"]["time_range"] = ["2000-01-01", "2000-01-02"]
    report = compare(champion, worse, lives, histories, data_checks=[])
    gates = {g["name"]: g for g in report["gates"]}
    assert not gates["no_regression_degradation"]["passed"]
    assert not report["passed"]
    save(champion, tmp_path)  # serialisation of a schema-4 bundle still works
