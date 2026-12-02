"""Actionable recommendations from an optimisation result.

Every number in a recommendation is the twin's *simulated* difference between the current
operating point and the recommended one; nothing is a measured improvement. Each
recommendation says what to change, why, and what the simulation expects.
"""

from typing import Any

from industrialtwin_common.fleet import MachineSpec

SIMULATED_NOTE = (
    "Simulated on the digital twin (the simulator's physics model with this machine's "
    "nameplate data). Not a measurement; physical control is disabled, so applying it is an "
    "operator decision."
)
_LABEL = {
    "energy_kw": ("electrical power", "kW"),
    "health_stress": ("health stress index", ""),
    "energy_per_output": ("energy per unit of output", "kWh per rated-output hour"),
    "downtime_risk": ("downtime risk", ""),
}


def _pct(new: float, old: float) -> float | None:
    return None if not old else round(100 * (new - old) / abs(old), 1)


def _changes(spec: MachineSpec, base: dict[str, Any], best: dict[str, Any]) -> list[str]:
    b, n = base["point"], best["point"]
    steps = []
    if abs(n["load_pct"] - b["load_pct"]) >= 0.5:
        verb = "Reduce" if n["load_pct"] < b["load_pct"] else "Increase"
        steps.append(f"{verb} load from {b['load_pct']:.0f} % to {n['load_pct']:.0f} %")
    if spec.speed_control == "vfd" and n["speed_pct"] is not None:
        if b["speed_pct"] is None:
            steps.append(f"Set the VFD speed to {n['speed_pct']:.0f} % of rated")
        elif abs(n["speed_pct"] - b["speed_pct"]) >= 0.5:
            verb = "Reduce" if n["speed_pct"] < b["speed_pct"] else "Increase"
            steps.append(
                f"{verb} VFD speed from {b['speed_pct']:.0f} % to {n['speed_pct']:.0f} % of rated"
            )
    return steps


def recommendations(spec: MachineSpec, result: dict[str, Any]) -> list[dict[str, Any]]:
    if result.get("status") != "ok":
        return [
            {
                "kind": "constraint",
                "title": "No safe operating point meets the demand",
                "actions": [],
                "why": [result.get("detail", "")],
                "expected": {},
                "simulated": True,
                "note": SIMULATED_NOTE,
            }
        ]
    base, best = result["baseline"], result["best"]
    if not result["recommend_change"] or best is None:
        keep_why = ["No simulated operating point scores better on the chosen weights."]
        if base["feasible"]:
            keep_why.append("The current point meets the demand inside all warning limits.")
        return [
            {
                "kind": "keep",
                "title": "Keep the current operating point",
                "actions": [],
                "why": keep_why,
                "expected": {},
                "simulated": True,
                "note": SIMULATED_NOTE,
            }
        ]

    expected: dict[str, Any] = {}
    why: list[str] = []
    for key, (label, unit) in _LABEL.items():
        old, new = base["objectives"][key], best["objectives"][key]
        expected[key] = {
            "current": old,
            "recommended": new,
            "change": round(new - old, 4),
            "change_pct": _pct(new, old),
            "unit": unit,
        }
        pct = _pct(new, old)
        if pct is not None and abs(pct) >= 1:
            direction = "lower" if new < old else "higher"
            why.append(f"{label.capitalize()} {abs(pct):.1f} % {direction} in the simulation.")
    expected["output_pct"] = {
        "current": base["output_pct"],
        "recommended": best["output_pct"],
        "change": round(best["output_pct"] - base["output_pct"], 2),
        "unit": "% of rated",
    }
    if not base["feasible"]:
        why.insert(0, "The current point breaks a constraint: " + "; ".join(base["violations"]))
    why.append(
        f"Still delivers {best['output_pct']:.1f} % of rated output and stays inside every "
        "warning limit in the simulation."
    )
    why.append(
        f"Chosen from {result['feasible']} feasible simulated points; downtime risk from the "
        f"{best['risk_source']}."
    )
    return [
        {
            "kind": "optimize",
            "title": "Adjust the operating point",
            "actions": _changes(spec, base, best),
            "why": why,
            "expected": expected,
            "simulated": True,
            "note": SIMULATED_NOTE,
        }
    ]


__all__ = ["SIMULATED_NOTE", "recommendations"]
