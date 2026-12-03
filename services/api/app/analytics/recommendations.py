"""Operational recommendations generated from analytics insights.

A recommendation is an insight turned into an action someone can accept, reject or complete,
with the evidence attached. Generation is idempotent:

- one open (new or accepted) recommendation per machine and condition; regenerating refreshes
  its evidence and ``last_detected_at`` instead of adding another;
- a condition rejected in the last ``REJECT_COOLDOWN`` is not recommended again;
- health and anomaly conditions already handled elsewhere are skipped: an open alert covers
  them, or a work order from a predictive-maintenance recommendation is open
  (``{tag}:wear``, ``{tag}:failure_risk``, ``{tag}:anomaly:*``). Those flows already ask
  for the same action, so a second recommendation would duplicate them.

Priority = severity weight x impact weight x confidence weight (higher first).
Impact describes measured evidence (e.g. kWh above the baseline over the analysed period);
nothing here is a projected or realised saving.

An accepted recommendation whose linked work order is completed is completed automatically.
"""

import asyncio
import logging
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.insights import analyse
from app.analytics.metrics import collect
from app.analytics.scope import site_scope
from app.core.workers import beat
from app.db.session import get_sessionmaker
from app.models import Asset, Site
from app.models.analytics import (
    OPEN_RECOMMENDATION_STATUSES,
    Recommendation,
    RecommendationStatus,
)
from app.models.operations import Incident, User, WorkOrder, WorkOrderPriority, WorkOrderStatus
from app.operations.audit import audit
from app.operations.lifecycle import OPEN_INCIDENT_STATUSES, OPEN_WORK_ORDER_STATUSES
from app.operations.recommend import ANOMALY_ACTIONS, WEAR_ACTIONS
from app.schemas.analytics import Insight, LinkRef, RecommendationOut

log = logging.getLogger(__name__)

WINDOW = timedelta(days=7)  # the period the generator analyses
BASELINE_DAYS = 14
REJECT_COOLDOWN = timedelta(days=7)
SEVERITY_WEIGHT = {"info": 1.0, "warning": 2.0, "high": 3.0, "critical": 4.0}
IMPACT_WEIGHT = {"low": 1.0, "medium": 2.0, "high": 3.0}
CONFIDENCE_WEIGHT = {"low": 0.5, "medium": 0.75, "high": 1.0}
COVERED_ELSEWHERE = {"health_worsening", "recurring_anomalies"}

TRANSITIONS: dict[RecommendationStatus, frozenset[RecommendationStatus]] = {
    RecommendationStatus.NEW: frozenset(
        {RecommendationStatus.ACCEPTED, RecommendationStatus.REJECTED}
    ),
    RecommendationStatus.ACCEPTED: frozenset(
        {RecommendationStatus.COMPLETED, RecommendationStatus.REJECTED}
    ),
    RecommendationStatus.REJECTED: frozenset(),
    RecommendationStatus.COMPLETED: frozenset(),
}

WORK_ORDER_PRIORITY = {
    "critical": WorkOrderPriority.URGENT,
    "high": WorkOrderPriority.HIGH,
    "warning": WorkOrderPriority.MEDIUM,
    "info": WorkOrderPriority.LOW,
}


def priority(severity: str, impact: str, confidence: str) -> float:
    return round(
        SEVERITY_WEIGHT[severity] * IMPACT_WEIGHT[impact] * CONFIDENCE_WEIGHT[confidence], 2
    )


@dataclass
class Draft:
    kind: str
    dedup_key: str
    title: str
    rationale: str
    action: str
    severity: str
    impact: str
    impact_detail: str
    confidence: str
    evidence: dict[str, Any]
    simulated: bool
    alert_ids: list[str]
    anomaly_ids: list[str]


def draft(ins: Insight, days: float) -> Draft:
    """The action for an insight. Actions are generic good practice, not OEM instructions."""
    e = ins.evidence
    tag = ins.tag
    period = f"the analysed {days:g} days"
    if ins.kind == "energy_above_baseline":
        pct = e.get("excess_pct") or 0.0
        impact = "high" if pct >= 25 else "medium"
        action = (
            f"Find out why {tag} draws more power at the same load: check for mechanical losses "
            "(bearing wear, misalignment, fouling or blockage), drive and control settings, and "
            "process changes such as higher pressure or flow. Compare with its rated power and "
            "recent maintenance."
        )
        detail = (
            f"{e.get('excess_kwh')} kWh above the load-adjusted baseline over {period} "
            "(measured excess consumption, not a projected saving)."
        )
        title = f"Investigate higher energy use on {tag}"
    elif ins.kind == "availability_drop":
        drop = e.get("drop_points") or 0.0
        impact = "high" if drop >= 25 else "medium"
        action = (
            f"Find out why {tag} stopped reporting: check the gateway, network and sensor power, "
            "then confirm with the site whether the stops were planned. If they were not, open "
            "an incident."
        )
        detail = f"{e.get('downtime_hours')} h without telemetry over {period}."
        title = f"Investigate lost availability on {tag}"
    elif ins.kind == "abnormal_state_increase":
        impact = "high" if (e.get("abnormal_pct") or 0) >= 25 else "medium"
        action = (
            f"Review the threshold alerts for {tag} to see which sensors passed their warning "
            "limits, inspect the corresponding components, and confirm the limits still match "
            "the machine's operating envelope."
        )
        detail = f"{e.get('abnormal_minutes')} min in warning or critical state over {period}."
        title = f"Inspect {tag}: more time outside warning limits"
    elif ins.kind == "health_worsening":
        level = e.get("failure_risk_level")
        impact = "high" if level == "high" else "medium"
        action = WEAR_ACTIONS.get(
            ins.machine_type, "Inspect the machine for wear; plan maintenance before failure."
        )
        rul = e.get("rul_hours")
        detail = f"Degradation rose by {e.get('change')}; latest failure risk {level}" + (
            f"; remaining life ≈ {rul:.0f} h (model estimate)." if rul else "."
        )
        title = f"Plan maintenance for {tag}: degradation is rising"
    elif ins.kind == "recurring_anomalies":
        cats = e.get("categories") or []
        counts = Counter(a.get("category") for a in ins.related_anomalies)
        top = counts.most_common(1)[0][0] if counts else (cats[0] if cats else "")
        impact = "high" if e.get("critical") else "medium"
        action = ANOMALY_ACTIONS.get(
            top or "", "Investigate the repeated anomalies and their common cause."
        )
        detail = f"{e.get('episodes')} anomaly episodes over {period}."
        title = f"Find the cause of repeated anomalies on {tag}"
    else:  # pragma: no cover - every insight kind is handled above
        raise ValueError(ins.kind)
    return Draft(
        kind=ins.kind,
        dedup_key=ins.kind,
        title=title,
        rationale=ins.explanation,
        action=action,
        severity=ins.severity,
        impact=impact,
        impact_detail=detail,
        confidence=ins.confidence,
        evidence={
            **e,
            "baseline_start": ins.baseline_start.isoformat() if ins.baseline_start else None,
            "baseline_end": ins.baseline_end.isoformat() if ins.baseline_end else None,
        },
        simulated=ins.simulated,
        alert_ids=[a["id"] for a in ins.related_alerts],
        anomaly_ids=[a["id"] for a in ins.related_anomalies],
    )


@dataclass
class Stats:
    created: int = 0
    updated: int = 0
    completed: int = 0
    insights: int = 0

    def add(self, other: "Stats") -> None:
        self.created += other.created
        self.updated += other.updated
        self.completed += other.completed
        self.insights += other.insights


def _m7_covered(keys: set[str], tag: str) -> bool:
    return any(
        k in (f"{tag}:wear", f"{tag}:failure_risk") or k.startswith(f"{tag}:anomaly:") for k in keys
    )


async def complete_from_work_orders(
    session: AsyncSession, site_ids: list[uuid.UUID], now: datetime
) -> int:
    """Accepted recommendations whose work order is completed become completed."""
    rows = (
        await session.execute(
            select(Recommendation, WorkOrder, Asset)
            .join(WorkOrder, WorkOrder.id == Recommendation.work_order_id)
            .join(Asset, Asset.id == Recommendation.asset_id)
            .where(
                Recommendation.status == RecommendationStatus.ACCEPTED,
                WorkOrder.status == WorkOrderStatus.COMPLETED,
                Asset.site_id.in_(site_ids),
            )
        )
    ).all()
    for rec, wo, asset in rows:
        rec.status = RecommendationStatus.COMPLETED
        rec.completed_at = wo.completed_at or now
        rec.status_note = f"Completed with WO-{wo.number}"
        audit(
            session,
            action="recommendation.completed",
            entity_type="recommendation",
            entity_id=rec.id,
            actor_id=None,
            site_id=asset.site_id,
            number=rec.number,
            machine=asset.tag,
            work_order=wo.number,
        )
    return len(rows)


async def generate_for_site(
    session: AsyncSession, site: Site, *, now: datetime | None = None
) -> Stats:
    """Analyse the last ``WINDOW`` of one site and create or refresh recommendations.
    The caller commits."""
    now = now or datetime.now(UTC)
    stats = Stats()
    stats.completed = await complete_from_work_orders(session, [site.id], now)
    scope = await site_scope(session, site, now - WINDOW, now, "day")
    if not scope.machines:
        return stats
    data = await collect(session, scope, now=now)
    report = await analyse(session, scope, data, baseline_days=BASELINE_DAYS)
    stats.insights = len(report.insights)
    if not report.insights:
        return stats
    ids = scope.ids
    open_recs = {
        (r.asset_id, r.dedup_key): r
        for r in await session.scalars(
            select(Recommendation).where(
                Recommendation.asset_id.in_(ids),
                Recommendation.status.in_(OPEN_RECOMMENDATION_STATUSES),
            )
        )
    }
    rejected = set(
        (
            await session.execute(
                select(Recommendation.asset_id, Recommendation.dedup_key).where(
                    Recommendation.asset_id.in_(ids),
                    Recommendation.status == RecommendationStatus.REJECTED,
                    Recommendation.decided_at >= now - REJECT_COOLDOWN,
                )
            )
        ).all()
    )
    wo_keys: dict[uuid.UUID, set[str]] = {}
    for aid, key in await session.execute(
        select(WorkOrder.asset_id, WorkOrder.recommendation_key).where(
            WorkOrder.asset_id.in_(ids),
            WorkOrder.recommendation_key.is_not(None),
            WorkOrder.status.in_(OPEN_WORK_ORDER_STATUSES),
        )
    ):
        if key:
            wo_keys.setdefault(aid, set()).add(key)
    incidents: dict[uuid.UUID, uuid.UUID] = {}
    for aid, iid in await session.execute(
        select(Incident.asset_id, Incident.id)
        .where(Incident.asset_id.in_(ids), Incident.status.in_(OPEN_INCIDENT_STATUSES))
        .order_by(Incident.opened_at)
    ):
        incidents[aid] = iid  # latest open incident wins
    days = (scope.end - scope.start).total_seconds() / 86400
    for ins in report.insights:
        aid = ins.machine_id
        if ins.kind in COVERED_ELSEWHERE and (
            ins.already_alerted or _m7_covered(wo_keys.get(aid, set()), ins.tag)
        ):
            continue
        d = draft(ins, round(days, 1))
        fields = {
            "title": d.title,
            "rationale": d.rationale,
            "action": d.action,
            "severity": d.severity,
            "impact": d.impact,
            "impact_detail": d.impact_detail,
            "confidence": d.confidence,
            "priority": priority(d.severity, d.impact, d.confidence),
            "evidence": d.evidence,
            "simulated": d.simulated,
            "alert_ids": d.alert_ids,
            "anomaly_ids": d.anomaly_ids,
            "last_detected_at": now,
        }
        existing = open_recs.get((aid, d.dedup_key))
        if existing is not None:
            for k, v in fields.items():
                setattr(existing, k, v)
            if existing.incident_id is None:
                existing.incident_id = incidents.get(aid)
            stats.updated += 1
            continue
        if (aid, d.dedup_key) in rejected:
            continue
        rec = Recommendation(
            id=uuid.uuid4(),
            asset_id=aid,
            kind=d.kind,
            dedup_key=d.dedup_key,
            status=RecommendationStatus.NEW,
            incident_id=incidents.get(aid),
            first_detected_at=now,
            **fields,
        )
        session.add(rec)
        await session.flush()
        audit(
            session,
            action="recommendation.created",
            entity_type="recommendation",
            entity_id=rec.id,
            actor_id=None,
            site_id=site.id,
            organization_id=site.organization_id,
            number=rec.number,
            machine=ins.tag,
            kind=d.kind,
            severity=d.severity,
        )
        stats.created += 1
    return stats


async def generate(
    session: AsyncSession, sites: list[Site], *, now: datetime | None = None
) -> Stats:
    total = Stats()
    for site in sites:
        total.add(await generate_for_site(session, site, now=now))
    return total


async def to_out(session: AsyncSession, recs: list[Recommendation]) -> list[RecommendationOut]:
    if not recs:
        return []
    assets = {
        a.id: (a, s)
        for a, s in (
            await session.execute(
                select(Asset, Site)
                .join(Site, Site.id == Asset.site_id)
                .where(Asset.id.in_({r.asset_id for r in recs}))
            )
        ).all()
    }
    user_ids = {r.decided_by_id for r in recs if r.decided_by_id}
    names = (
        {u.id: u.name for u in await session.scalars(select(User).where(User.id.in_(user_ids)))}
        if user_ids
        else {}
    )
    inc_ids = {r.incident_id for r in recs if r.incident_id}
    wo_ids = {r.work_order_id for r in recs if r.work_order_id}
    incs = (
        {i.id: i for i in await session.scalars(select(Incident).where(Incident.id.in_(inc_ids)))}
        if inc_ids
        else {}
    )
    wos = (
        {w.id: w for w in await session.scalars(select(WorkOrder).where(WorkOrder.id.in_(wo_ids)))}
        if wo_ids
        else {}
    )
    out = []
    for r in recs:
        a, s = assets[r.asset_id]
        inc = incs.get(r.incident_id) if r.incident_id else None
        wo = wos.get(r.work_order_id) if r.work_order_id else None
        out.append(
            RecommendationOut(
                id=r.id,
                number=r.number,
                machine_id=a.id,
                tag=a.tag,
                name=a.name,
                machine_type=a.asset_type.value,
                site_id=s.id,
                site_code=s.code,
                kind=r.kind,
                title=r.title,
                rationale=r.rationale,
                action=r.action,
                severity=r.severity,
                impact=r.impact,
                impact_detail=r.impact_detail,
                confidence=r.confidence,
                priority=r.priority,
                evidence=r.evidence,
                simulated=r.simulated,
                status=r.status,
                status_note=r.status_note,
                decided_by=names.get(r.decided_by_id) if r.decided_by_id else None,
                decided_at=r.decided_at,
                completed_at=r.completed_at,
                incident=(
                    LinkRef(id=inc.id, number=inc.number, title=inc.title, status=inc.status.value)
                    if inc
                    else None
                ),
                work_order=(
                    LinkRef(id=wo.id, number=wo.number, title=wo.title, status=wo.status.value)
                    if wo
                    else None
                ),
                alert_ids=[uuid.UUID(str(x)) for x in r.alert_ids or []],
                anomaly_ids=[uuid.UUID(str(x)) for x in r.anomaly_ids or []],
                first_detected_at=r.first_detected_at,
                last_detected_at=r.last_detected_at,
                created_at=r.created_at,
                updated_at=r.updated_at,
            )
        )
    return out


def ordering() -> list[Any]:
    """Open first, then highest priority, newest."""
    return [
        or_(
            Recommendation.status == RecommendationStatus.NEW,
            Recommendation.status == RecommendationStatus.ACCEPTED,
        ).desc(),
        Recommendation.priority.desc(),
        Recommendation.last_detected_at.desc(),
    ]


class RecommendationJob:
    """Generates recommendations for every active site, every ``interval_s`` seconds."""

    def __init__(self, interval_s: float) -> None:
        self.interval_s = interval_s

    async def run_once(self, now: datetime | None = None) -> Stats:
        async with get_sessionmaker()() as session:
            sites = list(await session.scalars(select(Site).where(Site.archived_at.is_(None))))
            stats = await generate(session, sites, now=now)
            await session.commit()
        if stats.created or stats.completed:
            log.info(
                "Recommendations: %s created, %s updated, %s completed",
                stats.created,
                stats.updated,
                stats.completed,
            )
        return stats

    async def run_forever(self) -> None:
        while True:
            try:
                await self.run_once()
                beat("analytics-recommendations")
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Recommendation generation failed; retrying next cycle")
            await asyncio.sleep(self.interval_s)
