"""Operational analytics: uptime, downtime, availability, utilisation, health trends,
failures and maintenance, per period, site and machine.

Reliability figures are only computed when there is enough history (``MIN_FAILURES``,
``MIN_RUNNING_HOURS``, ``MIN_REPAIRS``); otherwise the value is null and a note explains why.
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.energy import scope_out
from app.analytics.metrics import Agg, Collected, hours, period_floor, r
from app.analytics.scope import Scope
from app.models.operations import (
    Alert,
    AlertSeverity,
    Incident,
    WorkOrder,
    WorkOrderStatus,
)
from app.operations.lifecycle import OPEN_WORK_ORDER_STATUSES
from app.schemas.analytics import (
    HealthTrend,
    OperationsReport,
    OpsFigures,
    OpsMachine,
    OpsPeriod,
    OpsSite,
    Reliability,
)

MIN_FAILURES = 2
MIN_RUNNING_HOURS = 24.0
MIN_REPAIRS = 2
FAILURE_SEVERITIES = (AlertSeverity.HIGH, AlertSeverity.CRITICAL)

ASSUMPTIONS = [
    "Observed time starts at the machine's first stored reading (or the range start) and "
    "ends at the range end or the latest analytics refresh, whichever is earlier.",
    "Uptime = minutes with telemetry. Downtime = observed - uptime: the machine was offline, "
    "stopped or not reporting. Without a production schedule, planned and unplanned stops "
    "can't be told apart.",
    "Availability = uptime ÷ observed time. Utilisation = running minutes ÷ uptime, where a "
    "minute is running if its average speed (or, without speed, power) is above zero. Load "
    "is the mean utilisation the machine reports.",
    "A failure is an incident of high or critical severity opened in the range. MTBF = "
    f"running hours ÷ failures, shown with at least {MIN_FAILURES} failures and "
    f"{MIN_RUNNING_HOURS:.0f} running hours. MTTR = mean time from opening to resolving "
    f"those incidents, shown with at least {MIN_REPAIRS} resolved.",
    "Health on simulated machines is the simulator's ground truth; degradation trends come "
    "from the predictive-maintenance model's stored predictions.",
]

PREDICTION_TREND_SQL = """
    SELECT asset_id,
           count(*) AS n,
           (array_agg(degradation ORDER BY created_at))[1] AS first,
           (array_agg(degradation ORDER BY created_at DESC))[1] AS last,
           regr_slope(degradation, extract(epoch FROM created_at) / 86400.0) AS slope,
           regr_r2(degradation, extract(epoch FROM created_at) / 86400.0) AS r2,
           (array_agg(failure_risk ORDER BY created_at DESC))[1] AS risk,
           (array_agg(failure_risk_level ORDER BY created_at DESC))[1] AS level,
           (array_agg(rul_hours ORDER BY created_at DESC))[1] AS rul
    FROM machine_predictions
    WHERE asset_id = ANY(:ids) AND created_at >= :start AND created_at < :end
    GROUP BY asset_id
"""

PREDICTION_SERIES_SQL = """
    SELECT (date_trunc(:granularity, created_at AT TIME ZONE :tz) AT TIME ZONE :tz) AS period,
           avg(degradation)
    FROM machine_predictions
    WHERE asset_id = ANY(:ids) AND created_at >= :start AND created_at < :end
    GROUP BY period
"""


@dataclass
class Events:
    """Incidents, alerts and work orders per machine in the range."""

    incidents: dict[uuid.UUID, list[Incident]] = field(default_factory=lambda: defaultdict(list))
    critical_alerts: dict[uuid.UUID, int] = field(default_factory=lambda: defaultdict(int))
    created: dict[uuid.UUID, list[WorkOrder]] = field(default_factory=lambda: defaultdict(list))
    completed: dict[uuid.UUID, list[WorkOrder]] = field(default_factory=lambda: defaultdict(list))
    open_now: dict[uuid.UUID, int] = field(default_factory=lambda: defaultdict(int))
    overdue_now: dict[uuid.UUID, int] = field(default_factory=lambda: defaultdict(int))


async def load_events(session: AsyncSession, scope: Scope, now: datetime) -> Events:
    ev = Events()
    ids = scope.ids
    if not ids:
        return ev
    in_range = (Incident.opened_at >= scope.start) & (Incident.opened_at < scope.end)
    for inc in await session.scalars(select(Incident).where(Incident.asset_id.in_(ids), in_range)):
        ev.incidents[inc.asset_id].append(inc)
    rows = await session.execute(
        select(Alert.asset_id, func.count())
        .where(
            Alert.asset_id.in_(ids),
            Alert.peak_severity == AlertSeverity.CRITICAL,
            Alert.first_seen_at >= scope.start,
            Alert.first_seen_at < scope.end,
        )
        .group_by(Alert.asset_id)
    )
    for aid, n in rows:
        ev.critical_alerts[aid] = int(n)
    for wo in await session.scalars(
        select(WorkOrder).where(
            WorkOrder.asset_id.in_(ids),
            (
                (WorkOrder.created_at >= scope.start) & (WorkOrder.created_at < scope.end)
                | (WorkOrder.completed_at >= scope.start) & (WorkOrder.completed_at < scope.end)
                | WorkOrder.status.in_(OPEN_WORK_ORDER_STATUSES)
            ),
        )
    ):
        if scope.start <= wo.created_at < scope.end:
            ev.created[wo.asset_id].append(wo)
        if wo.completed_at and scope.start <= wo.completed_at < scope.end:
            ev.completed[wo.asset_id].append(wo)
        if wo.status in OPEN_WORK_ORDER_STATUSES:
            ev.open_now[wo.asset_id] += 1
            if wo.due_at is not None and wo.due_at < now:
                ev.overdue_now[wo.asset_id] += 1
    return ev


def ops_figures(agg: Agg) -> OpsFigures:
    return OpsFigures(
        observed_hours=hours(agg.observed),
        uptime_hours=hours(min(agg.reporting, agg.observed)),
        downtime_hours=hours(agg.downtime),
        running_hours=hours(agg.running),
        idle_hours=hours(agg.idle),
        availability_pct=r(agg.availability_pct),
        utilization_pct=r(agg.utilization_pct),
        load_pct=r(agg.load_pct),
        degraded_hours=hours(agg.degraded),
        abnormal_hours=hours(agg.abnormal),
        avg_health_pct=r(100.0 * agg.avg_health) if agg.avg_health is not None else None,
        data_source=agg.data_source,
    )


def _hours_between(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() / 3600.0


def reliability(ids: list[uuid.UUID], agg: Agg, ev: Events) -> Reliability:
    incidents = [i for mid in ids for i in ev.incidents[mid]]
    failures = [i for i in incidents if i.severity in FAILURE_SEVERITIES]
    running_h = agg.running / 60.0
    mtbf = mtbf_note = None
    if len(failures) < MIN_FAILURES:
        mtbf_note = f"Needs at least {MIN_FAILURES} failures in the range ({len(failures)} so far)"
    elif running_h < MIN_RUNNING_HOURS:
        mtbf_note = f"Needs at least {MIN_RUNNING_HOURS:.0f} running hours ({running_h:.1f} so far)"
    else:
        mtbf = round(running_h / len(failures), 2)
    repaired = [i for i in failures if i.resolved_at is not None]
    mttr = mttr_note = None
    if len(repaired) < MIN_REPAIRS:
        mttr_note = f"Needs at least {MIN_REPAIRS} resolved failures ({len(repaired)} so far)"
    else:
        mttr = round(
            sum(_hours_between(i.opened_at, i.resolved_at) for i in repaired if i.resolved_at)
            / len(repaired),
            2,
        )
    completed = [w for mid in ids for w in ev.completed[mid]]
    repairs = [
        _hours_between(w.started_at, w.completed_at)
        for w in completed
        if w.started_at and w.completed_at and w.status == WorkOrderStatus.COMPLETED
    ]
    return Reliability(
        incidents_opened=len(incidents),
        failures=len(failures),
        critical_alerts=sum(ev.critical_alerts[mid] for mid in ids),
        mtbf_hours=mtbf,
        mtbf_note=mtbf_note,
        mttr_hours=mttr,
        mttr_note=mttr_note,
        work_orders_created=sum(len(ev.created[mid]) for mid in ids),
        work_orders_completed=len(completed),
        open_work_orders=sum(ev.open_now[mid] for mid in ids),
        overdue_work_orders=sum(ev.overdue_now[mid] for mid in ids),
        mean_repair_hours=round(sum(repairs) / len(repairs), 2) if repairs else None,
    )


async def health_trends(session: AsyncSession, scope: Scope) -> dict[uuid.UUID, HealthTrend]:
    out: dict[uuid.UUID, HealthTrend] = {}
    if not scope.ids:
        return out
    rows = await session.execute(
        text(PREDICTION_TREND_SQL), {"ids": scope.ids, "start": scope.start, "end": scope.end}
    )
    for aid, n, first, last, slope, r2, risk, level, rul in rows:
        out[aid] = HealthTrend(
            predictions=int(n),
            degradation_start=r(first, 3),
            degradation_end=r(last, 3),
            degradation_change=r(last - first, 3)
            if first is not None and last is not None
            else None,
            slope_per_day=r(slope, 4) if n >= 3 else None,
            r2=r(r2, 3) if n >= 3 else None,
            latest_failure_risk=r(risk, 3),
            latest_failure_risk_level=level,
            latest_rul_hours=r(rul, 1),
        )
    return out


EMPTY_TREND = HealthTrend(
    predictions=0,
    degradation_start=None,
    degradation_end=None,
    degradation_change=None,
    slope_per_day=None,
    r2=None,
    latest_failure_risk=None,
    latest_failure_risk_level=None,
    latest_rul_hours=None,
)


def _in(at: datetime | None, p0: datetime, p1: datetime) -> bool:
    return at is not None and p0 <= at < p1


async def operations_report(
    session: AsyncSession,
    scope: Scope,
    data: Collected,
    *,
    limit: int = 100,
    offset: int = 0,
    now: datetime | None = None,
) -> OperationsReport:
    now = now or datetime.now(UTC)
    ev = await load_events(session, scope, now)
    trends = await health_trends(session, scope)
    degradation: dict[datetime, float] = {}
    if scope.ids:
        rows = await session.execute(
            text(PREDICTION_SERIES_SQL),
            {
                "ids": scope.ids,
                "start": scope.start,
                "end": scope.end,
                "granularity": scope.granularity,
                "tz": scope.timezone,
            },
        )
        degradation = {p.astimezone(UTC): float(v) for p, v in rows if v is not None}
    ids = scope.ids
    all_failures = [i for mid in ids for i in ev.incidents[mid] if i.severity in FAILURE_SEVERITIES]
    all_completed = [w for mid in ids for w in ev.completed[mid]]
    series: list[OpsPeriod] = []
    for p0, p1 in data.periods:
        agg = data.period(p0)
        # Predictions are grouped by full period; the first period may be clipped.
        key = period_floor(p0, scope.granularity, scope.timezone)
        series.append(
            OpsPeriod(
                start=p0,
                end=p1,
                availability_pct=r(agg.availability_pct),
                utilization_pct=r(agg.utilization_pct),
                downtime_hours=hours(agg.downtime),
                abnormal_hours=hours(agg.abnormal),
                avg_health_pct=r(100.0 * agg.avg_health) if agg.avg_health is not None else None,
                avg_degradation=r(degradation.get(key), 3),
                failures=sum(1 for i in all_failures if _in(i.opened_at, p0, p1)),
                work_orders_completed=sum(1 for w in all_completed if _in(w.completed_at, p0, p1)),
            )
        )
    by_site = []
    for sid, sids in data.by_site().items():
        m0 = next(m for m in scope.machines if m.site_id == sid)
        agg = data.total(sids)
        by_site.append(
            OpsSite(
                id=sid,
                code=m0.site_code,
                name=m0.site_name,
                machines=len(sids),
                figures=ops_figures(agg),
                reliability=reliability(sids, agg, ev),
            )
        )
    machines = []
    for m in scope.machines[offset : offset + limit]:
        agg = data.machine(m.id)
        machines.append(
            OpsMachine(
                machine_id=m.id,
                tag=m.tag,
                name=m.name,
                machine_type=m.machine_type,
                site_id=m.site_id,
                site_code=m.site_code,
                figures=ops_figures(agg),
                reliability=reliability([m.id], agg, ev),
                health=trends.get(m.id, EMPTY_TREND),
            )
        )
    total = data.total()
    return OperationsReport(
        scope=scope_out(scope, data),
        totals=ops_figures(total),
        reliability=reliability(ids, total, ev),
        series=series,
        by_site=by_site,
        by_machine=machines,
        machines_total=len(scope.machines),
        limit=limit,
        offset=offset,
        assumptions=ASSUMPTIONS,
    )
