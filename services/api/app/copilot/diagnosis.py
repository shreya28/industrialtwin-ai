"""Explainable machine diagnosis.

The evidence is gathered with the same tools the copilot uses (so the same access checks
apply) and sorted by code into three kinds that are never mixed:

* ``facts``: measured — the machine's state and reasons, readings against its limits,
  active alerts — each with its timestamp and source;
* ``predictions``: model outputs — health, failure risk, remaining useful life and the
  anomaly assessment — each with its model version, confidence and age;
* ``interpretation``: what the language model reads into that evidence, clearly labelled.
  Without a model it is omitted rather than imitated.

``evidence_coverage`` grades how much evidence there is and how fresh it is. It is not a
probability that the interpretation is right.
"""

import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.copilot import prompts
from app.copilot.agent import Answer
from app.copilot.llm import LLMError, LLMProvider
from app.copilot.tools import ToolContext, ToolRun, run_tool
from app.core.config import Settings
from app.models.copilot import AnswerMode

STALE_READING_MIN = 15.0
STALE_PREDICTION_MIN = 60.0


@dataclass
class Diagnosis:
    machine: dict[str, Any]
    generated_at: str
    facts: list[dict[str, Any]] = field(default_factory=list)
    predictions: list[dict[str, Any]] = field(default_factory=list)
    unavailable: list[str] = field(default_factory=list)
    freshness: dict[str, Any] = field(default_factory=dict)
    evidence_coverage: str = "low"
    coverage_reasons: list[str] = field(default_factory=list)
    interpretation: str | None = None
    interpretation_note: str = ""


def _age(at: str | None, now: datetime) -> float | None:
    if not at:
        return None
    return round((now - datetime.fromisoformat(at)).total_seconds() / 60, 1)


def _fact(
    statement: str, source: str, at: str | None, link: str | None = None, level: str = "info"
) -> dict[str, Any]:
    return {"statement": statement, "source": source, "at": at, "link": link, "level": level}


def _limit_level(value: float, lim: dict[str, float]) -> tuple[str, str] | None:
    if lim.get("alarm_high") is not None and value > lim["alarm_high"]:
        return "alarm", f"above the alarm limit {lim['alarm_high']}"
    if lim.get("alarm_low") is not None and value < lim["alarm_low"]:
        return "alarm", f"below the alarm limit {lim['alarm_low']}"
    if lim.get("warn_high") is not None and value > lim["warn_high"]:
        return "warning", f"above the warning limit {lim['warn_high']}"
    if lim.get("warn_low") is not None and value < lim["warn_low"]:
        return "warning", f"below the warning limit {lim['warn_low']}"
    return None


async def gather(ctx: ToolContext, machine: str) -> tuple[Diagnosis, list[ToolRun]]:
    m = await ctx.machine(machine)
    runs = {
        name: await run_tool(ctx, name, args)
        for name, args in (
            ("get_machine_status", {"machine": m.tag}),
            ("get_sensor_trend", {"machine": m.tag, "hours": 24}),
            ("get_anomalies", {"machine": m.tag, "hours": 24}),
            ("get_failure_risk", {"machine": m.tag}),
            ("list_alerts", {"machine": m.tag, "active": True}),
        )
    }
    link = f"/machines/{m.id}"
    d = Diagnosis(
        machine={
            "id": m.id,
            "tag": m.tag,
            "name": m.name,
            "type": m.machine_type,
            "site": m.site_code,
            "link": link,
        },
        generated_at=ctx.now.isoformat(),
    )

    status = runs["get_machine_status"]
    reading_age: float | None = None
    if status.ok and status.output:
        s = status.output.data
        reading_age = s["data_age_minutes"]
        d.freshness["last_reading_at"] = s["last_reading_at"]
        d.freshness["reading_age_minutes"] = reading_age
        level = {"critical": "alarm", "warning": "warning", "degraded": "warning"}.get(
            s["state"], "info"
        )
        d.facts.append(
            _fact(
                f"State is {s['state']}"
                + (f" since {s['state_since']}" if s["state_since"] else "")
                + (
                    ": " + "; ".join(r for r in s["state_reasons"] if r)
                    if s["state_reasons"]
                    else ""
                ),
                "machine state",
                s["state_since"] or s["last_reading_at"],
                link,
                level,
            )
        )
        for metric, value in s["latest"].items():
            lim = s["limits"].get(metric) or {}
            if (hit := _limit_level(value, lim)) is not None:
                d.facts.append(
                    _fact(
                        f"Latest {metric} is {value}, {hit[1]}",
                        "latest reading",
                        s["last_reading_at"],
                        link,
                        hit[0],
                    )
                )
        if s["last_reading_at"] is None:
            d.unavailable.append("No readings have been received from this machine.")
    else:
        d.unavailable.append(f"Machine status: {status.error}")

    trend = runs["get_sensor_trend"]
    if trend.ok and trend.output:
        t = trend.output.data
        for metric, st in t["metrics"].items():
            above = st.get("points_above_warn_high")
            if above:
                d.facts.append(
                    _fact(
                        f"{metric} was above its warning limit in {above} of {st['points']} "
                        f"intervals over 24 h (max {st['max']} at {st['max_at']}, "
                        f"mean {st['mean']})",
                        "readings, last 24 h",
                        st["max_at"],
                        link,
                        "warning",
                    )
                )
            elif (
                st["points"] >= 2
                and st["first"]
                and abs(st["change"] or 0) > 0.2 * abs(st["first"])
            ):
                d.facts.append(
                    _fact(
                        f"{metric} moved from {st['first']} to {st['last']} over 24 h "
                        f"(min {st['min']}, max {st['max']})",
                        "readings, last 24 h",
                        st["max_at"],
                        link,
                    )
                )
        if not t["metrics"]:
            d.unavailable.append("No readings in the last 24 hours.")
    else:
        d.unavailable.append(f"Reading trend: {trend.error}")

    alerts = runs["list_alerts"]
    if alerts.ok and alerts.output:
        for a in alerts.output.data["alerts"][:6]:
            d.facts.append(
                _fact(
                    f"Active {a['severity']} alert: {a['title']}"
                    + (" (simulated)" if a["simulated"] else ""),
                    f"alert ({a['rule']})",
                    a["last_seen_at"],
                    f"{link}#operations",
                    "alarm" if a["severity"] == "critical" else "warning",
                )
            )

    risk = runs["get_failure_risk"]
    prediction_age: float | None = None
    if risk.ok and risk.output:
        r = risk.output.data
        p = r["prediction"]
        prediction_age = _age(p["created_at"], ctx.now)
        d.freshness["prediction_at"] = p["created_at"]
        d.freshness["prediction_age_minutes"] = prediction_age
        d.predictions.append(
            {
                "kind": "health",
                "statement": f"Health {r['health_score']} / 100 ({r['health_status']}); predicted "
                f"failure risk level {r['risk_level']} within {r['horizon_hours']} h (model "
                f"score {round(r['failure_risk'] * 100)}%"
                + (
                    f", alarm threshold {round(r['decision_threshold'] * 100, 2)}%)"
                    if r["decision_threshold"] is not None
                    else ")"
                )
                + (
                    f"; remaining useful life about {r['rul_hours']} h"
                    if r["rul_hours"] is not None and not p["rul_capped"]
                    else ""
                ),
                "model_version": p["model_version"],
                "confidence": p["confidence"],
                "data_completeness": p["data_completeness"],
                "at": p["created_at"],
                "stale": r["stale"],
                "link": f"{link}#predictions",
            }
        )
    else:
        d.unavailable.append(f"Health prediction: {risk.error}")

    anomalies = runs["get_anomalies"]
    if anomalies.ok and anomalies.output:
        a = anomalies.output.data
        latest = a.get("latest_assessment")
        if latest:
            contrib = ", ".join(
                f"{c['sensor']} ({round(c['share'] * 100)}%)" for c in latest["top_contributors"]
            )
            d.predictions.append(
                {
                    "kind": "anomaly",
                    "statement": f"Anomaly detector: {latest['severity']}, {latest['status']}"
                    + (f"; sensors contributing most: {contrib}" if contrib else "")
                    + ". Contributions show association with the score, not cause.",
                    "model_version": None,
                    "confidence": None,
                    "data_completeness": latest["data_completeness"],
                    "at": latest["assessed_at"],
                    "stale": False,
                    "link": f"{link}#anomalies",
                }
            )
        if a["episodes"]:
            e = a["episodes"][0]
            d.facts.append(
                _fact(
                    f"{a['episodes_total']} anomaly episode(s) recorded in the last 24 h; latest "
                    f"{e['severity']} {e['category']} from {e['started_at']}"
                    + ("" if e["ended_at"] else " (ongoing)"),
                    "anomaly episodes",
                    e["started_at"],
                    f"{link}#anomalies",
                    "warning",
                )
            )
        if not latest:
            d.unavailable.append("No anomaly assessment for this machine.")
    else:
        d.unavailable.append(f"Anomaly history: {anomalies.error}")

    # Evidence coverage: how much evidence there is and how fresh, not certainty.
    reasons = []
    score = 0
    if reading_age is not None and reading_age <= STALE_READING_MIN:
        score += 1
    else:
        reasons.append("readings are missing or older than 15 minutes")
    if prediction_age is not None and prediction_age <= STALE_PREDICTION_MIN:
        score += 1
        completeness = d.predictions[0]["data_completeness"]
        if completeness is not None and completeness < 0.8:
            reasons.append(f"the prediction used incomplete data ({round(completeness * 100)}%)")
            score -= 1
        if d.predictions[0]["confidence"] == "low":
            reasons.append("the model reports low confidence")
            score -= 1
    else:
        reasons.append("no prediction from the last hour")
    if any(p["kind"] == "anomaly" for p in d.predictions):
        score += 1
    else:
        reasons.append("no anomaly assessment")
    d.evidence_coverage = "high" if score >= 3 else "medium" if score == 2 else "low"
    d.coverage_reasons = reasons
    return d, list(runs.values())


async def diagnose(
    ctx: ToolContext,
    provider: LLMProvider,
    settings: Settings,
    machine: str,
    *,
    allow_model: bool = True,
) -> tuple[Diagnosis, Answer]:
    started = time.perf_counter()
    d, runs = await gather(ctx, machine)
    usage = Answer(text="", mode=AnswerMode.GROUNDED, runs=runs)
    evidence = {
        "machine": d.machine,
        "facts": [f["statement"] + f" (at {f['at']})" for f in d.facts],
        "predictions": [
            {
                k: p[k]
                for k in (
                    "statement",
                    "model_version",
                    "confidence",
                    "data_completeness",
                    "at",
                    "stale",
                )
            }
            for p in d.predictions
        ],
        "unavailable": d.unavailable,
        "evidence_coverage": d.evidence_coverage,
        "coverage_reasons": d.coverage_reasons,
    }
    if not d.facts and not d.predictions:
        d.interpretation_note = "There is no evidence to interpret."
    elif not provider.configured() or not allow_model:
        d.interpretation_note = (
            "No AI interpretation: no language model is configured."
            if not provider.configured()
            else "No AI interpretation: your daily language-model budget is used up."
        )
        usage.error_kind = "not_configured" if not provider.configured() else "budget"
    else:
        try:
            completion = await provider.complete(
                model=settings.copilot_model,
                system=prompts.DIAGNOSIS_SYSTEM,
                messages=[{"role": "user", "content": json.dumps(evidence, default=str)}],
                tools=[],
                max_tokens=min(2_000, settings.copilot_max_tokens),
                effort=settings.copilot_diagnosis_effort,
                timeout_s=settings.copilot_timeout_s,
            )
            usage.llm_calls = 1
            usage.usage.add(completion.usage)
            usage.model = completion.model
            usage.mode = AnswerMode.MODEL
            d.interpretation = completion.text.strip() or None
            d.interpretation_note = (
                "AI interpretation of the evidence above. It is not a confirmed cause; verify "
                "on the machine before acting."
            )
        except LLMError as exc:
            usage.error_kind = exc.kind
            d.interpretation_note = f"No AI interpretation: the language model failed ({exc.kind})."
    usage.latency_ms = int((time.perf_counter() - started) * 1000)
    return d, usage
