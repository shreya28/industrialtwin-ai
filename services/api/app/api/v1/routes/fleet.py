"""Fleet overview across the caller's sites (milestone 8).

Every number comes from stored data: machine states, latest readings and predictions,
alerts, incidents, work orders, and per-minute averages of the telemetry. Metrics with no
data source (production output, planned time) are listed as unavailable instead of being
estimated.
"""

import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import Select, func, select, text
from sqlalchemy.dialects.postgresql import distinct_on

from app.api.access import AccessDep
from app.api.deps import SessionDep
from app.models import AssetType, MachinePrediction, MachineState
from app.models.operations import (
    Alert,
    AlertSeverity,
    AlertStatus,
    Incident,
    WorkOrder,
    WorkOrderStatus,
)
from app.operations.lifecycle import OPEN_INCIDENT_STATUSES, OPEN_WORK_ORDER_STATUSES
from app.schemas.fleet import (
    DataSource,
    FleetOverview,
    FleetTotals,
    SiteComparison,
    SiteEnergy,
    SiteHealth,
    SiteRisk,
    UnavailableMetric,
)
from app.telemetry.queries import MachineRow, machine_rows

router = APIRouter(prefix="/fleet", tags=["fleet"])

MAX_RANGE = timedelta(days=31)
DEFAULT_RANGE = timedelta(hours=24)
PENDING = (WorkOrderStatus.PENDING, WorkOrderStatus.SCHEDULED)

UNAVAILABLE = [
    UnavailableMetric(
        metric="operational_efficiency",
        reason="Needs production counts and planned production time (OEE); no data source "
        "provides them.",
    ),
    UnavailableMetric(
        metric="energy_cost",
        reason="No tariff or metering data; energy is estimated from reported power only.",
    ),
]

# Per machine and minute: average power and utilization; then per machine over the range.
ENERGY_SQL = text(
    """
    SELECT asset_id,
           sum(p) / 60.0 AS kwh,
           avg(u) AS utilization,
           count(*) AS minutes
    FROM (
        SELECT asset_id, date_trunc('minute', time) AS m,
               avg(power_kw) AS p, avg(utilization_pct) AS u
        FROM machine_readings
        WHERE asset_id = ANY(:ids) AND time >= :start AND time < :end
        GROUP BY asset_id, m
    ) per_minute
    GROUP BY asset_id
    """
)


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)


def _round(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


@router.get("/overview", response_model=FleetOverview)
async def fleet_overview(
    session: SessionDep,
    access: AccessDep,
    site_id: Annotated[list[uuid.UUID] | None, Query(description="Limit to these sites")] = None,
    machine_type: AssetType | None = None,
    state: Annotated[
        MachineState | None, Query(description="Only machines currently in this state")
    ] = None,
    start: Annotated[datetime | None, Query(description="Default: end - 24 h")] = None,
    end: Annotated[datetime | None, Query(description="Default: now")] = None,
    include_archived: bool = False,
) -> FleetOverview:
    now = datetime.now(UTC)
    end = _aware(end) or now
    start = _aware(start) or end - DEFAULT_RANGE
    if start >= end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "start must be before end")
    if end - start > MAX_RANGE:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "range cannot exceed 31 days")

    sites = set(access.site_ids)
    if site_id:
        for sid in site_id:
            access.require_site(sid)
        sites = set(site_id)
    if not include_archived:
        sites = {s for s in sites if not access.sites[s].archived}

    rows = await machine_rows(session, machine_type=machine_type, site_ids=sites)
    if state is not None:
        rows = [r for r in rows if r.effective_state is state]
    by_site: dict[uuid.UUID, list[MachineRow]] = defaultdict(list)
    for r in rows:
        by_site[r.asset.site_id].append(r)
    asset_ids = [r.asset.id for r in rows]
    site_of = {r.asset.id: r.asset.site_id for r in rows}
    tag_of = {r.asset.id: r.asset.tag for r in rows}

    # Latest prediction per machine.
    preds = (
        await session.scalars(
            select(MachinePrediction)
            .where(MachinePrediction.asset_id.in_(asset_ids))
            .ext(distinct_on(MachinePrediction.asset_id))
            .order_by(MachinePrediction.asset_id, MachinePrediction.created_at.desc())
        )
    ).all()
    preds_by_site: dict[uuid.UUID, list[MachinePrediction]] = defaultdict(list)
    for p in preds:
        preds_by_site[site_of[p.asset_id]].append(p)

    # Energy and utilization over the range.
    energy: dict[uuid.UUID, tuple[float | None, float | None, int]] = {}
    if asset_ids:
        for aid, kwh, util, minutes in await session.execute(
            ENERGY_SQL, {"ids": asset_ids, "start": start, "end": end}
        ):
            energy[aid] = (kwh, util, minutes)
    range_minutes = max(1.0, (end - start).total_seconds() / 60)

    async def counts(stmt: Select[uuid.UUID, int]) -> Counter[uuid.UUID]:
        out: Counter[uuid.UUID] = Counter()
        for aid, n in await session.execute(stmt):
            out[site_of[aid]] += n
        return out

    alert_rows = await session.execute(
        select(Alert.asset_id, Alert.severity, func.count())
        .where(Alert.asset_id.in_(asset_ids), Alert.status != AlertStatus.RESOLVED)
        .group_by(Alert.asset_id, Alert.severity)
    )
    active_alerts: dict[uuid.UUID, Counter[str]] = defaultdict(Counter)
    for aid, sev, n in alert_rows:
        active_alerts[site_of[aid]][sev.value] += n
    open_incidents = await counts(
        select(Incident.asset_id, func.count())
        .where(Incident.asset_id.in_(asset_ids), Incident.status.in_(OPEN_INCIDENT_STATUSES))
        .group_by(Incident.asset_id)
    )
    pending = await counts(
        select(WorkOrder.asset_id, func.count())
        .where(WorkOrder.asset_id.in_(asset_ids), WorkOrder.status.in_(PENDING))
        .group_by(WorkOrder.asset_id)
    )
    overdue = await counts(
        select(WorkOrder.asset_id, func.count())
        .where(
            WorkOrder.asset_id.in_(asset_ids),
            WorkOrder.status.in_(OPEN_WORK_ORDER_STATUSES),
            WorkOrder.due_at < now,
        )
        .group_by(WorkOrder.asset_id)
    )
    raised = await counts(
        select(Alert.asset_id, func.count())
        .where(
            Alert.asset_id.in_(asset_ids), Alert.first_seen_at >= start, Alert.first_seen_at < end
        )
        .group_by(Alert.asset_id)
    )
    opened = await counts(
        select(Incident.asset_id, func.count())
        .where(
            Incident.asset_id.in_(asset_ids), Incident.opened_at >= start, Incident.opened_at < end
        )
        .group_by(Incident.asset_id)
    )
    completed = await counts(
        select(WorkOrder.asset_id, func.count())
        .where(
            WorkOrder.asset_id.in_(asset_ids),
            WorkOrder.completed_at >= start,
            WorkOrder.completed_at < end,
        )
        .group_by(WorkOrder.asset_id)
    )

    comparisons: list[SiteComparison] = []
    for sid in sorted(sites, key=lambda s: access.sites[s].code):
        ref = access.sites[sid]
        machines = by_site.get(sid, [])
        states = Counter(r.effective_state.value for r in machines)
        site_preds = preds_by_site.get(sid, [])
        health = [100 * (1 - p.degradation) for p in site_preds]
        riskiest = max(site_preds, key=lambda p: p.failure_risk, default=None)
        site_energy = [energy[r.asset.id] for r in machines if r.asset.id in energy]
        kwh_values = [e[0] for e in site_energy if e[0] is not None]
        util_values = [e[1] for e in site_energy if e[1] is not None]
        minutes = sum(e[2] for e in site_energy)
        reporting = [r for r in machines if r.latest is not None]
        simulated = [r.latest.sim_health is not None for r in reporting if r.latest]
        source: DataSource = (
            "none"
            if not simulated
            else "simulated"
            if all(simulated)
            else "real"
            if not any(simulated)
            else "mixed"
        )
        alerts = active_alerts.get(sid, Counter())
        comparisons.append(
            SiteComparison(
                site_id=sid,
                code=ref.code,
                name=ref.name,
                archived=ref.archived,
                machines=len(machines),
                machines_by_state={s.value: states.get(s.value, 0) for s in MachineState},
                health=SiteHealth(
                    mean_health_pct=_round(sum(health) / len(health)) if health else None,
                    min_health_pct=_round(min(health)) if health else None,
                    machines_with_prediction=len(site_preds),
                ),
                risk=SiteRisk(
                    max_failure_risk=_round(riskiest.failure_risk, 3) if riskiest else None,
                    machines_high_risk=sum(p.failure_risk_level == "high" for p in site_preds),
                    riskiest_machine=tag_of.get(riskiest.asset_id) if riskiest else None,
                ),
                energy=SiteEnergy(
                    energy_kwh=_round(sum(kwh_values)) if kwh_values else None,
                    utilization_pct=_round(sum(util_values) / len(util_values))
                    if util_values
                    else None,
                    coverage_pct=_round(100 * minutes / (range_minutes * len(machines)))
                    if machines
                    else None,
                    machines_reporting=len(site_energy),
                ),
                active_alerts={s.value: alerts.get(s.value, 0) for s in AlertSeverity},
                active_alerts_total=sum(alerts.values()),
                open_incidents=open_incidents.get(sid, 0),
                pending_work_orders=pending.get(sid, 0),
                overdue_work_orders=overdue.get(sid, 0),
                alerts_raised=raised.get(sid, 0),
                incidents_opened=opened.get(sid, 0),
                work_orders_completed=completed.get(sid, 0),
                data_source=source,
            )
        )

    all_states = Counter(r.effective_state.value for r in rows)
    energies = [c.energy.energy_kwh for c in comparisons if c.energy.energy_kwh is not None]
    totals = FleetTotals(
        sites=len(comparisons),
        machines=len(rows),
        machines_by_state={s.value: all_states.get(s.value, 0) for s in MachineState},
        active_alerts=sum(c.active_alerts_total for c in comparisons),
        critical_alerts=sum(c.active_alerts[AlertSeverity.CRITICAL.value] for c in comparisons),
        open_incidents=sum(c.open_incidents for c in comparisons),
        pending_work_orders=sum(c.pending_work_orders for c in comparisons),
        overdue_work_orders=sum(c.overdue_work_orders for c in comparisons),
        energy_kwh=_round(sum(energies)) if energies else None,
    )
    ranking = sorted(
        comparisons,
        key=lambda c: (
            c.risk.max_failure_risk is None,
            -(c.risk.max_failure_risk or 0),
            -c.risk.machines_high_risk,
            c.code,
        ),
    )
    notes = [
        "Health and failure risk come from the predictive models, trained on simulated "
        "run-to-failure data; they rank machines and are not validated on real equipment.",
        "Energy is estimated from reported power averaged per minute; minutes without "
        "telemetry are not filled in (see coverage).",
    ]
    if any(c.data_source in ("simulated", "mixed") for c in comparisons):
        notes.append("Sites marked simulated are fed by the built-in simulator.")
    return FleetOverview(
        generated_at=now,
        start=start,
        end=end,
        totals=totals,
        sites=comparisons,
        risk_ranking=[c.site_id for c in ranking],
        unavailable=UNAVAILABLE,
        notes=notes,
    )
