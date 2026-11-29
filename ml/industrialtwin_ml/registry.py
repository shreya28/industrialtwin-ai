"""Model version history, controlled promotion and rollback.

Bundles live in ``MODEL_DIR/<version>/`` (as in M4) and ``MODEL_DIR/LATEST`` names the
model that is served — the *champion*. This module adds ``MODEL_DIR/registry.json``:

- every version with its status (``champion``, ``candidate``, ``rejected``, ``retired``,
  ``rolled_back``), parent, data range and the gate report it was evaluated with;
- an append-only history of promotions and rollbacks.

Rules: a candidate is written next to the champion but never becomes ``LATEST`` by itself.
``promote`` only succeeds for a candidate whose stored gate report passed. ``rollback``
returns to the champion that was replaced last. A directory from before the registry (only
``LATEST``) is adopted as-is, with its model recorded as the champion.
"""

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REGISTRY_FILE = "registry.json"
LATEST_FILE = "LATEST"


class RegistryError(RuntimeError):
    """A requested registry action is not allowed (e.g. promoting a failed candidate)."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _write_atomic(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _bundle_info(model_dir: Path, version: str) -> dict[str, Any]:
    """Light metadata from a bundle's metrics.json (no model loading)."""
    metrics = model_dir / version / "metrics.json"
    if not metrics.exists():
        return {}
    data = json.loads(metrics.read_text())
    ds = data.get("dataset", {})
    tasks = data.get("tasks", {})
    summary = {}
    for name, task in tasks.items():
        selected = task.get("test", {}).get("selected", {})
        key = "roc_auc" if task.get("kind") == "classification" else "mae"
        summary[name] = {"algorithm": selected.get("algorithm"), key: selected.get(key)}
    return {
        "schema": data.get("schema"),
        "created_at": data.get("created_at"),
        "data_range": ds.get("time_range"),
        "data_fingerprint": ds.get("fingerprint"),
        "readings": ds.get("readings"),
        "summary": summary,
        "has_anomaly_layer": "anomaly" in data,
    }


def load(model_dir: Path) -> dict[str, Any]:
    """The registry; adopts a pre-registry ``LATEST`` as champion (not written until saved)."""
    path = model_dir / REGISTRY_FILE
    if path.exists():
        registry: dict[str, Any] = json.loads(path.read_text())
        return registry
    registry = {"champion": None, "versions": {}, "history": []}
    latest = model_dir / LATEST_FILE
    if latest.exists():
        version = latest.read_text().strip()
        registry["champion"] = version
        registry["versions"][version] = {
            "version": version,
            "status": "champion",
            "parent": None,
            "registered_at": _now(),
            "note": "adopted: served before the registry existed (no gate report)",
            "gates": None,
            **_bundle_info(model_dir, version),
        }
    return registry


def save(model_dir: Path, registry: dict[str, Any]) -> None:
    _write_atomic(model_dir / REGISTRY_FILE, json.dumps(registry, indent=2, default=str))


def _serve(model_dir: Path, version: str) -> None:
    if not (model_dir / version).is_dir():
        raise RegistryError(f"bundle directory missing for {version}")
    _write_atomic(model_dir / LATEST_FILE, version + "\n")


def register_initial(model_dir: Path, version: str, reason: str) -> dict[str, Any]:
    """First model of an empty registry: it becomes champion (nothing to compare with)."""
    registry = load(model_dir)
    if registry["champion"] is not None:
        raise RegistryError("a champion exists; new models must go through candidate evaluation")
    registry["versions"][version] = {
        "version": version,
        "status": "champion",
        "parent": None,
        "registered_at": _now(),
        "note": reason,
        "gates": None,
        **_bundle_info(model_dir, version),
    }
    registry["champion"] = version
    registry["history"].append(
        {"action": "initial", "version": version, "from": None, "at": _now(), "reason": reason}
    )
    _serve(model_dir, version)
    save(model_dir, registry)
    return registry


def register_candidate(model_dir: Path, version: str, report: dict[str, Any]) -> dict[str, Any]:
    """Record an evaluated candidate: status ``candidate`` if every gate passed, else
    ``rejected``. Never changes what is served."""
    registry = load(model_dir)
    registry["versions"][version] = {
        "version": version,
        "status": "candidate" if report["passed"] else "rejected",
        "parent": registry["champion"],
        "registered_at": _now(),
        "note": report.get("trigger"),
        "gates": report,
        **_bundle_info(model_dir, version),
    }
    save(model_dir, registry)
    return registry


def promote(model_dir: Path, version: str, reason: str) -> dict[str, Any]:
    """Make a passing candidate the champion (served)."""
    registry = load(model_dir)
    entry = registry["versions"].get(version)
    if entry is None:
        raise RegistryError(f"unknown version {version}")
    if entry["status"] != "candidate":
        raise RegistryError(f"{version} is {entry['status']}, only candidates can be promoted")
    gates = entry.get("gates") or {}
    if not gates.get("passed"):
        failed = [g["name"] for g in gates.get("gates", []) if not g["passed"]]
        raise RegistryError(f"{version} did not pass its evaluation gates: {failed}")
    previous = registry["champion"]
    if previous and previous in registry["versions"]:
        registry["versions"][previous]["status"] = "retired"
    entry["status"] = "champion"
    entry["promoted_at"] = _now()
    registry["champion"] = version
    registry["history"].append(
        {"action": "promote", "version": version, "from": previous, "at": _now(), "reason": reason}
    )
    _serve(model_dir, version)
    save(model_dir, registry)
    return registry


def rollback(model_dir: Path, reason: str) -> dict[str, Any]:
    """Return to the champion that the current one replaced."""
    registry = load(model_dir)
    current = registry["champion"]
    previous = next(
        (
            h["from"]
            for h in reversed(registry["history"])
            if h["action"] == "promote" and h["version"] == current and h["from"]
        ),
        None,
    )
    if previous is None:
        raise RegistryError("nothing to roll back to (the champion was not promoted over another)")
    if not (model_dir / previous).is_dir():
        raise RegistryError(f"previous champion {previous} is no longer on disk")
    registry["versions"][current]["status"] = "rolled_back"
    registry["versions"][previous]["status"] = "champion"
    registry["champion"] = previous
    registry["history"].append(
        {"action": "rollback", "version": previous, "from": current, "at": _now(), "reason": reason}
    )
    _serve(model_dir, previous)
    save(model_dir, registry)
    return registry
