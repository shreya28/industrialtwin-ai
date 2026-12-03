"""Anomaly and trend analysis over the rollups: the selected range against a baseline.

The baseline is the ``baseline_days`` immediately before the range. Each rule needs a
minimum amount of data in both windows; machines without it are listed in ``skipped``
rather than guessed about. Every insight explains why it was flagged and carries the numbers.

Rules:

- ``energy_above_baseline``: load-normalised energy. A line ``kW = a + b x load%`` is fitted
  to the machine's baseline 15-minute buckets; the range's actual energy is compared with what
  that line predicts at the loads actually seen. Flagged at ≥ 10 % excess when most buckets
  are above the line (consistent, not one spike).
- ``availability_drop``: availability fell ≥ 10 points against the baseline.
- ``abnormal_state_increase``: share of time in warning/critical rose ≥ 5 points (and ≥ 30 min).
- ``health_worsening``: the predictive-maintenance model's degradation rose ≥ 0.05 over the
  range with a consistent upward trend (R² ≥ 0.5, ≥ 6 predictions).
- ``recurring_anomalies``: ≥ 3 anomaly episodes in the range and more than in the baseline.

Insights do not raise alerts. When an open alert already covers the condition (the alert
engine's health, failure-risk, anomaly, threshold and offline rules), the insight links
it and says so instead of duplicating it.
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.energy import scope_out
from app.analytics.metrics import Collected, r
from app.analytics.operations import health_trends
from app.analytics.scope import MachineInfo, Scope
from app.models import MachineAnomaly
from app.models.operations import Alert, AlertRule, AlertStatus
from app.schemas.analytics import Insight, InsightsReport

ENERGY_MIN_BASELINE_BUCKETS = 96  # 24 h of 15-minute buckets
ENERGY_MIN_CURRENT_BUCKETS = 8  # 2 h
ENERGY_EXCESS_PCT = 10.0
ENERGY_HIGH_PCT = 25.0
ENERGY_CONSISTENCY = 0.6  # share of current buckets above the baseline line
AVAILABILITY_DROP = 10.0
AVAILABILITY_MIN_HOURS = 6.0
ABNORMAL_RISE = 5.0
ABNORMAL_MIN_MINUTES = 30
HEALTH_RISE = 0.05
HEALTH_MIN_PREDICTIONS = 6
HEALTH_MIN_R2 = 0.5
ANOMALY_MIN_EPISODES = 3

# Alert rules that already cover an insight kind (open alerts are linked, not duplicated).
COVERED_BY: dict[str, tuple[AlertRule, ...]] = {
    "health_worsening": (AlertRule.FAILURE_RISK, AlertRule.HEALTH),
    "recurring_anomalies": (AlertRule.ANOMALY,),
    "abnormal_state_increase": (AlertRule.THRESHOLD,),
    "availability_drop": (AlertRule.OFFLINE,),
}

ENERGY_SQL = """
WITH base AS (
    SELECT asset_id,
           power_sum_kw / power_minutes AS p,
           utilization_sum / utilization_minutes AS u
    FROM machine_rollups
    WHERE asset_id = ANY(:ids) AND bucket >= :b0 AND bucket < :b1
      AND power_minutes >= 5 AND utilization_minutes >= 5
),
fit AS (
    SELECT asset_id, count(*) AS n,
           regr_intercept(p, u) AS a, regr_slope(p, u) AS b, regr_r2(p, u) AS r2,
           avg(p) AS mean_p, stddev_samp(u) AS sd_u
    FROM base GROUP BY asset_id
),
cur AS (
    SELECT asset_id,
           power_sum_kw / power_minutes AS p,
           utilization_sum / utilization_minutes AS u,
           power_minutes AS m
    FROM machine_rollups
    WHERE asset_id = ANY(:ids) AND bucket >= :c0 AND bucket < :c1
      AND power_minutes >= 5 AND utilization_minutes >= 5
)
SELECT f.asset_id, f.n, f.a, f.b, f.r2, f.mean_p, f.sd_u,
       count(c.*) AS n_cur,
       sum(c.p * c.m) / 60.0 AS actual_kwh,
       sum(CASE WHEN f.sd_u >= 1 AND f.b IS NOT NULL THEN f.a + f.b * c.u ELSE f.mean_p END
           * c.m) / 60.0 AS expected_kwh,
       avg(CASE WHEN c.p > (CASE WHEN f.sd_u >= 1 AND f.b IS NOT NULL
                                 THEN f.a + f.b * c.u ELSE f.mean_p END)
                THEN 1.0 ELSE 0.0 END) AS above_share,
       avg(c.u) AS load_cur
FROM fit f LEFT JOIN cur c ON c.asset_id = f.asset_id
GROUP BY f.asset_id, f.n, f.a, f.b, f.r2, f.mean_p, f.sd_u
"""

WINDOW_SQL = """
    SELECT asset_id,
           sum(minutes_reporting)::int AS reporting,
           sum(minutes_warning + minutes_critical)::int AS abnormal
    FROM machine_rollups
    WHERE asset_id = ANY(:ids) AND bucket >= :start AND bucket < :end
    GROUP BY asset_id
"""


@dataclass
class Window:
    start: datetime
    end: datetime


def _severity_for(pct: float, high: float) -> str:
    return "high" if pct >= high else "warning"


def _confidence(score: float) -> str:
    return "high" if score >= 0.75 else "medium" if score >= 0.45 else "low"


def _ref(m: MachineInfo) -> dict[str, Any]:
    return {
        "machine_id": m.id,
        "tag": m.tag,
        "name": m.name,
        "machine_type": m.machine_type,
        "site_id": m.site_id,
        "site_code": m.site_code,
    }


async def _open_alerts(session: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[Alert]]:
    out: dict[uuid.UUID, list[Alert]] = defaultdict(list)
    if ids:
        for a in await session.scalars(
            select(Alert).where(Alert.asset_id.in_(ids), Alert.status != AlertStatus.RESOLVED)
        ):
            out[a.asset_id].append(a)
    return out


async def _anomalies(
    session: AsyncSession, ids: list[uuid.UUID], start: datetime, end: datetime
) -> dict[uuid.UUID, list[MachineAnomaly]]:
    out: dict[uuid.UUID, list[MachineAnomaly]] = defaultdict(list)
    if ids:
        for a in await session.scalars(
            select(MachineAnomaly)
            .where(
                MachineAnomaly.asset_id.in_(ids),
                MachineAnomaly.started_at >= start,
                MachineAnomaly.started_at < end,
            )
            .order_by(MachineAnomaly.started_at)
        ):
            out[a.asset_id].append(a)
    return out


async def _windows(
    session: AsyncSession, ids: list[uuid.UUID], w: Window
) -> dict[uuid.UUID, tuple[int, int]]:
    rows = await session.execute(text(WINDOW_SQL), {"ids": ids, "start": w.start, "end": w.end})
    return {aid: (rep, ab) for aid, rep, ab in rows}


def _observed(first: datetime | None, w: Window, through: datetime) -> float:
    if first is None:
        return 0.0
    lo, hi = max(w.start, first), min(w.end, through)
    return max(0.0, (hi - lo).total_seconds() / 60.0)


async def analyse(
    session: AsyncSession, scope: Scope, data: Collected, *, baseline_days: int = 14
) -> InsightsReport:
    ids = scope.ids
    cur = Window(scope.start, scope.end)
    base = Window(scope.start - timedelta(days=baseline_days), scope.start)
    insights: list[Insight] = []
    skipped: list[dict[str, Any]] = []
    checked: dict[str, int] = defaultdict(int)
    if not ids:
        return InsightsReport(
            scope=scope_out(scope, data),
            baseline_days=baseline_days,
            insights=[],
            checked={},
            skipped=[],
        )
    alerts = await _open_alerts(session, ids)
    anomalies_cur = await _anomalies(session, ids, cur.start, cur.end)
    anomalies_base = await _anomalies(session, ids, base.start, base.end)
    by_id = scope.by_id

    def add(
        m: MachineInfo,
        kind: str,
        severity: str,
        title: str,
        explanation: str,
        evidence: dict[str, Any],
        confidence: str,
        simulated: bool,
        anomalies: list[MachineAnomaly] | None = None,
    ) -> None:
        covering = [a for a in alerts[m.id] if a.rule in COVERED_BY.get(kind, ())]
        insights.append(
            Insight(
                **_ref(m),
                key=f"{kind}:{m.id}",
                kind=kind,
                severity=severity,
                title=title,
                explanation=explanation,
                evidence=evidence,
                confidence=confidence,
                simulated=simulated,
                baseline_start=base.start,
                baseline_end=base.end,
                related_alerts=[
                    {
                        "id": str(a.id),
                        "rule": a.rule.value,
                        "severity": a.severity.value,
                        "title": a.title,
                        "status": a.status.value,
                    }
                    for a in covering
                ],
                related_anomalies=[
                    {
                        "id": str(x.id),
                        "started_at": x.started_at.isoformat(),
                        "severity": x.severity,
                        "status": x.status,
                        "category": x.category,
                    }
                    for x in (anomalies or [])[-10:]
                ],
                already_alerted=bool(covering),
            )
        )

    # --- energy, load-normalised ---------------------------------------------------------
    rows = await session.execute(
        text(ENERGY_SQL),
        {"ids": ids, "b0": base.start, "b1": base.end, "c0": cur.start, "c1": cur.end},
    )
    seen = set()
    for aid, n, a, b, r2, _mean_p, sd_u, n_cur, actual, expected, above, load_cur in rows:
        seen.add(aid)
        m = by_id[aid]
        if n < ENERGY_MIN_BASELINE_BUCKETS or (n_cur or 0) < ENERGY_MIN_CURRENT_BUCKETS:
            skipped.append(
                {
                    "machine_id": str(aid),
                    "tag": m.tag,
                    "rule": "energy_above_baseline",
                    "reason": f"needs {ENERGY_MIN_BASELINE_BUCKETS // 4} h of baseline "
                    f"and {ENERGY_MIN_CURRENT_BUCKETS // 4} h of current data",
                }
            )
            continue
        checked["energy_above_baseline"] += 1
        if not expected or expected <= 0:
            continue
        excess = 100.0 * (actual - expected) / expected
        if excess < ENERGY_EXCESS_PCT or (above or 0) < ENERGY_CONSISTENCY:
            continue
        model = (
            "load-adjusted line"
            if sd_u is not None and sd_u >= 1 and b is not None
            else "baseline mean power"
        )
        fit = float(r2) if r2 is not None and model == "load-adjusted line" else 0.5
        conf = _confidence(
            0.4 * min(1.0, n / (ENERGY_MIN_BASELINE_BUCKETS * 7)) + 0.3 * fit + 0.3 * float(above)
        )
        agg = data.machine(aid)
        add(
            m,
            "energy_above_baseline",
            _severity_for(excess, ENERGY_HIGH_PCT),
            f"{m.tag} used {excess:.0f}% more energy than its baseline at the same load",
            f"Over the range it used {actual:.1f} kWh; its {baseline_days}-day baseline "
            f"({model}, {n} buckets) predicts {expected:.1f} kWh at the loads it actually ran "
            f"(mean {load_cur:.0f}%). {100 * float(above):.0f}% of 15-minute periods were above "
            "the baseline, so this is sustained rather than a single spike.",
            {
                "actual_kwh": r(actual, 2),
                "expected_kwh": r(expected, 2),
                "excess_kwh": r(actual - expected, 2),
                "excess_pct": r(excess),
                "baseline_buckets": n,
                "current_buckets": n_cur,
                "model": model,
                "intercept_kw": r(a, 3),
                "kw_per_load_pct": r(b, 4),
                "r2": r(r2, 3),
                "share_above_baseline_pct": r(100 * float(above)),
                "mean_load_pct": r(load_cur),
                "threshold_pct": ENERGY_EXCESS_PCT,
            },
            conf,
            agg.data_source != "real",
        )
    for aid in ids:
        if aid not in seen:
            skipped.append(
                {
                    "machine_id": str(aid),
                    "tag": by_id[aid].tag,
                    "rule": "energy_above_baseline",
                    "reason": "no baseline data",
                }
            )

    # --- availability and abnormal state time ------------------------------------------------
    wb = await _windows(session, ids, base)
    wc = await _windows(session, ids, cur)
    for aid in ids:
        m = by_id[aid]
        ob = _observed(data.first_data.get(aid), base, data.through)
        oc = _observed(data.first_data.get(aid), cur, data.through)
        if ob < AVAILABILITY_MIN_HOURS * 60 or oc < AVAILABILITY_MIN_HOURS * 60:
            skipped.append(
                {
                    "machine_id": str(aid),
                    "tag": m.tag,
                    "rule": "availability_drop",
                    "reason": f"needs {AVAILABILITY_MIN_HOURS:.0f} h observed in both windows",
                }
            )
            continue
        rb, ab = wb.get(aid, (0, 0))
        rc, ac = wc.get(aid, (0, 0))
        avail_b, avail_c = 100.0 * min(rb, ob) / ob, 100.0 * min(rc, oc) / oc
        checked["availability_drop"] += 1
        simulated = data.machine(aid).data_source != "real"
        if avail_b - avail_c >= AVAILABILITY_DROP:
            drop = avail_b - avail_c
            add(
                m,
                "availability_drop",
                "high" if drop >= 25 else "warning",
                f"{m.tag} availability fell from {avail_b:.0f}% to {avail_c:.0f}%",
                f"It reported telemetry for {avail_c:.1f}% of the observed time in the range, "
                f"against {avail_b:.1f}% in the {baseline_days}-day baseline. Missing "
                "telemetry means the machine was offline, stopped or disconnected.",
                {
                    "availability_pct": r(avail_c),
                    "baseline_availability_pct": r(avail_b),
                    "drop_points": r(drop),
                    "downtime_hours": r((oc - min(rc, oc)) / 60, 2),
                    "threshold_points": AVAILABILITY_DROP,
                },
                _confidence(min(1.0, oc / (24 * 60)) * 0.5 + 0.5),
                simulated,
            )
        if rb and rc:
            checked["abnormal_state_increase"] += 1
            sb, sc = 100.0 * ab / rb, 100.0 * ac / rc
            if sc - sb >= ABNORMAL_RISE and ac >= ABNORMAL_MIN_MINUTES:
                add(
                    m,
                    "abnormal_state_increase",
                    "high" if sc >= 25 else "warning",
                    f"{m.tag} spent {sc:.0f}% of its running time in warning or critical",
                    f"Warning/critical state took {ac} min ({sc:.1f}% of reporting time) in the "
                    f"range, against {sb:.1f}% in the baseline: sensor readings are past their "
                    "warning limits more often.",
                    {
                        "abnormal_minutes": ac,
                        "abnormal_pct": r(sc),
                        "baseline_abnormal_pct": r(sb),
                        "rise_points": r(sc - sb),
                        "threshold_points": ABNORMAL_RISE,
                    },
                    _confidence(min(1.0, rc / (24 * 60)) * 0.5 + 0.4),
                    simulated,
                )

    # --- health trend from the predictive-maintenance model --------------------------------
    trends = await health_trends(session, scope)
    for aid in ids:
        m = by_id[aid]
        t = trends.get(aid)
        if t is None or t.predictions < HEALTH_MIN_PREDICTIONS:
            skipped.append(
                {
                    "machine_id": str(aid),
                    "tag": m.tag,
                    "rule": "health_worsening",
                    "reason": f"needs {HEALTH_MIN_PREDICTIONS} predictions in the range",
                }
            )
            continue
        checked["health_worsening"] += 1
        change, r2v = t.degradation_change or 0.0, t.r2 or 0.0
        if change >= HEALTH_RISE and (t.slope_per_day or 0) > 0 and r2v >= HEALTH_MIN_R2:
            level = t.latest_failure_risk_level or "unknown"
            # Model risk levels are low / elevated / high.
            sev = "high" if level == "high" or change >= 0.15 else "warning"
            add(
                m,
                "health_worsening",
                sev,
                f"{m.tag} degradation is rising "
                f"({t.degradation_start:.2f} → {t.degradation_end:.2f})",
                f"Across {t.predictions} predictions in the range the model's degradation estimate "
                f"rose by {change:.2f} (trend {t.slope_per_day:+.3f}/day, R² {r2v:.2f}). Latest "
                f"failure risk is {level}"
                + (
                    f", remaining life ≈ {t.latest_rul_hours:.0f} h." if t.latest_rul_hours else "."
                ),
                {
                    "predictions": t.predictions,
                    "degradation_start": t.degradation_start,
                    "degradation_end": t.degradation_end,
                    "change": t.degradation_change,
                    "slope_per_day": t.slope_per_day,
                    "r2": t.r2,
                    "failure_risk": t.latest_failure_risk,
                    "failure_risk_level": level,
                    "rul_hours": t.latest_rul_hours,
                    "threshold_change": HEALTH_RISE,
                },
                _confidence(0.5 * r2v + 0.5 * min(1.0, t.predictions / 30)),
                data.machine(aid).data_source != "real",
                anomalies_cur[aid],
            )

    # --- anomaly recurrence (links the anomaly-detection episodes) ---------------------------
    for aid in ids:
        m = by_id[aid]
        n_cur, n_base = len(anomalies_cur[aid]), len(anomalies_base[aid])
        checked["recurring_anomalies"] += 1
        if n_cur >= ANOMALY_MIN_EPISODES and n_cur > n_base:
            eps = anomalies_cur[aid]
            categories = sorted({e.category for e in eps})
            crit = sum(1 for e in eps if e.severity == "critical")
            add(
                m,
                "recurring_anomalies",
                "high" if crit else "warning",
                f"{m.tag} had {n_cur} anomaly episodes (baseline: {n_base})",
                f"The anomaly detector opened {n_cur} episodes in the range "
                f"({crit} critical; categories: {', '.join(categories)}), against {n_base} in "
                f"the {baseline_days}-day baseline. Repeated episodes suggest a persistent "
                "cause rather than isolated events.",
                {
                    "episodes": n_cur,
                    "baseline_episodes": n_base,
                    "critical": crit,
                    "categories": categories,
                    "threshold_episodes": ANOMALY_MIN_EPISODES,
                },
                _confidence(0.5 + 0.1 * min(5, n_cur - n_base)),
                data.machine(aid).data_source != "real",
                eps,
            )

    rank = {"critical": 3, "high": 2, "warning": 1, "info": 0}
    insights.sort(key=lambda i: (-rank[i.severity], i.site_code, i.tag, i.kind))
    return InsightsReport(
        scope=scope_out(scope, data),
        baseline_days=baseline_days,
        insights=insights,
        checked=dict(checked),
        skipped=skipped,
    )
