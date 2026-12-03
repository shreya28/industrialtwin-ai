"""Alert engine: keeps the ``alerts`` table in step with the machines' current conditions.

Every evaluation:

1. derives the current conditions (``rules.conditions_for``) from the machine state, the two
   latest predictions and the open anomaly episodes of every monitored machine;
2. reconciles them with the unresolved alerts (``reconcile``): a condition with an open
   alert updates it, a new condition creates one (never a duplicate: a partial unique index
   allows one unresolved alert per condition), and an alert whose condition has been absent
   for ``clear_hold`` resolves itself;
3. records audit entries and incident timeline events, and notifies responders of critical
   alerts;
4. reminds assignees of maintenance that is due soon.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.workers import beat
from app.db.session import get_sessionmaker
from app.models import (
    Asset,
    MachineAnomaly,
    MachinePrediction,
    MachineReading,
    MachineStateRecord,
    Site,
)
from app.models.operations import (
    SEVERITY_RANK,
    Alert,
    AlertSeverity,
    AlertStatus,
    Incident,
    IncidentEvent,
    Notification,
    WorkOrder,
    WorkOrderStatus,
)
from app.operations.audit import audit
from app.operations.notify import NotificationService
from app.operations.rules import (
    AnomalyFacts,
    Condition,
    MachineFacts,
    PredictionFacts,
    conditions_for,
)
from app.telemetry.hub import Hub

logger = logging.getLogger(__name__)


@dataclass
class Changes:
    created: list[Alert] = field(default_factory=list)
    updated: list[Alert] = field(default_factory=list)
    severity_changed: list[tuple[Alert, AlertSeverity]] = field(default_factory=list)
    clearing: list[Alert] = field(default_factory=list)
    resolved: list[Alert] = field(default_factory=list)

    @property
    def any(self) -> bool:
        return bool(self.created or self.severity_changed or self.resolved or self.clearing)


def _new_alert(c: Condition, now: datetime) -> Alert:
    return Alert(
        id=uuid.uuid4(),
        asset_id=c.asset_id,
        rule=c.rule,
        dedup_key=c.dedup_key,
        severity=c.severity,
        peak_severity=c.severity,
        status=AlertStatus.ACTIVE,
        title=c.title,
        description=c.description,
        recommended_action=c.recommended_action,
        source_type=c.source_type,
        source_id=c.source_id,
        evidence=c.evidence,
        simulated=c.simulated,
        first_seen_at=now,
        last_seen_at=now,
        cleared_since=None,
        occurrences=1,
    )


def reconcile(
    conditions: list[Condition],
    open_alerts: list[Alert],
    now: datetime,
    clear_hold: timedelta,
) -> Changes:
    """Pure: update ``open_alerts`` in place and return what changed."""
    changes = Changes()
    by_key = {(a.asset_id, str(a.rule), a.dedup_key): a for a in open_alerts}
    present: set[tuple[uuid.UUID, str, str]] = set()
    for c in conditions:
        if c.key in present:  # the same condition twice in one pass: keep the first
            continue
        present.add(c.key)
        alert = by_key.get(c.key)
        if alert is None:
            alert = _new_alert(c, now)
            changes.created.append(alert)
            continue
        if alert.cleared_since is not None:  # it came back within the hold: same alert
            alert.occurrences += 1
            alert.cleared_since = None
        if alert.severity != c.severity:
            changes.severity_changed.append((alert, alert.severity))
            if SEVERITY_RANK[c.severity] > SEVERITY_RANK[alert.severity]:
                # Worse than when it was acknowledged: it needs attention again.
                alert.status = AlertStatus.ACTIVE
            alert.severity = c.severity
            if SEVERITY_RANK[c.severity] > SEVERITY_RANK[alert.peak_severity]:
                alert.peak_severity = c.severity
        alert.title = c.title
        alert.description = c.description
        alert.recommended_action = c.recommended_action
        alert.source_type, alert.source_id = c.source_type, c.source_id
        alert.evidence = c.evidence
        alert.simulated = c.simulated
        alert.last_seen_at = now
        changes.updated.append(alert)
    for key, alert in by_key.items():
        if key in present:
            continue
        if alert.cleared_since is None:
            alert.cleared_since = now
            changes.clearing.append(alert)
        elif now - alert.cleared_since >= clear_hold:
            alert.status = AlertStatus.RESOLVED
            alert.resolved_at = now
            alert.resolution = "condition_cleared"
            changes.resolved.append(alert)
    return changes


async def load_facts(
    session: AsyncSession, now: datetime, prediction_max_age: timedelta
) -> tuple[
    list[MachineFacts], dict[uuid.UUID, list[PredictionFacts]], dict[uuid.UUID, list[AnomalyFacts]]
]:
    rows = await session.execute(
        select(
            Asset.id,
            Asset.tag,
            Asset.name,
            Asset.asset_type,
            MachineStateRecord.state,
            MachineStateRecord.reasons,
        )
        .join(MachineStateRecord, MachineStateRecord.asset_id == Asset.id)
        .join(Site, Site.id == Asset.site_id)
        .where(Site.archived_at.is_(None))  # archived sites raise no new alerts
        .order_by(Asset.tag)
    )
    machines_raw = list(rows)
    asset_ids = [r[0] for r in machines_raw]
    if not asset_ids:
        return [], {}, {}

    # Simulator ground truth on the latest reading marks the machine as simulated.
    latest = (
        select(MachineReading.sim_health)
        .where(MachineReading.asset_id == Asset.id)
        .order_by(MachineReading.time.desc())
        .limit(1)
        .correlate(Asset)
        .scalar_subquery()
    )
    sim_rows = await session.execute(select(Asset.id, latest).where(Asset.id.in_(asset_ids)))
    simulated = {aid: sim is not None for aid, sim in sim_rows}

    machines = [
        MachineFacts(
            asset_id=aid,
            tag=tag,
            name=name,
            state=state,
            reasons=tuple(str(r) for r in (reasons or [])),
            # No reading at all yet: treat as simulated (every machine is, today).
            simulated=simulated.get(aid, True),
            machine_type=str(asset_type),
        )
        for aid, tag, name, asset_type, state, reasons in machines_raw
    ]

    rank = (
        func.row_number()
        .over(partition_by=MachinePrediction.asset_id, order_by=MachinePrediction.created_at.desc())
        .label("rank")
    )
    recent = (
        select(MachinePrediction, rank)
        .where(MachinePrediction.created_at >= now - prediction_max_age)
        .subquery()
    )
    pred_rows = await session.execute(
        select(MachinePrediction)
        .join(recent, recent.c.id == MachinePrediction.id)
        .where(recent.c.rank <= 2)
        .order_by(MachinePrediction.asset_id, MachinePrediction.created_at.desc())
    )
    predictions: dict[uuid.UUID, list[PredictionFacts]] = {}
    for (p,) in pred_rows:
        predictions.setdefault(p.asset_id, []).append(
            PredictionFacts(
                id=p.id,
                model_version=p.model_version,
                failure_risk=p.failure_risk,
                failure_risk_level=p.failure_risk_level,
                degradation=p.degradation,
                rul_hours=p.rul_hours,
                confidence=p.confidence,
            )
        )

    anomaly_rows = await session.scalars(
        select(MachineAnomaly)
        .where(MachineAnomaly.ended_at.is_(None))
        .order_by(MachineAnomaly.started_at)
    )
    anomalies: dict[uuid.UUID, list[AnomalyFacts]] = {}
    for a in anomaly_rows:
        if a.severity not in ("warning", "critical") and not a.alert:
            continue
        anomalies.setdefault(a.asset_id, []).append(
            AnomalyFacts(
                id=a.id,
                severity=a.severity,
                status=a.status,
                category=a.category,
                alert=a.alert,
                reasons=tuple(str(r) for r in (a.reasons or [])[:3]),
            )
        )
    return machines, predictions, anomalies


class AlertEngine:
    def __init__(
        self,
        hub: Hub,
        notifier: NotificationService,
        *,
        clear_hold_s: float,
        prediction_max_age_s: float,
        maintenance_notice_h: float,
    ) -> None:
        self.hub = hub
        self.notifier = notifier
        self.clear_hold = timedelta(seconds=clear_hold_s)
        self.prediction_max_age = timedelta(seconds=prediction_max_age_s)
        self.maintenance_notice = timedelta(hours=maintenance_notice_h)
        self.last_run_at: datetime | None = None

    async def evaluate(self, now: datetime | None = None) -> Changes:
        now = now or datetime.now(UTC)
        async with get_sessionmaker()() as session:
            changes, notes = await self.evaluate_in(session, now)
            await session.commit()
        await self.notifier.deliver(notes)
        if changes.any:
            self.hub.publish(
                {
                    "type": "alerts",
                    "created": len(changes.created),
                    "resolved": len(changes.resolved),
                }
            )
        self.last_run_at = now
        return changes

    async def evaluate_in(
        self, session: AsyncSession, now: datetime
    ) -> tuple[Changes, list[Notification]]:
        machines, predictions, anomalies = await load_facts(session, now, self.prediction_max_age)
        conditions: list[Condition] = []
        for m in machines:
            conditions += conditions_for(
                m, predictions.get(m.asset_id, []), anomalies.get(m.asset_id, [])
            )
        open_alerts = list(
            await session.scalars(
                select(Alert).where(Alert.status != AlertStatus.RESOLVED).with_for_update()
            )
        )
        changes = reconcile(conditions, open_alerts, now, self.clear_hold)
        tags = {m.asset_id: m.tag for m in machines}
        notes: list[Notification] = []
        responders: dict[uuid.UUID, list[uuid.UUID]] = {}

        async def critical(alert: Alert, what: str) -> None:
            if alert.asset_id not in responders:
                responders[alert.asset_id] = await self.notifier.responders(session, alert.asset_id)
            recipients: list[uuid.UUID | None] = list(responders[alert.asset_id])
            if alert.incident_id is not None:
                inc = await session.get(Incident, alert.incident_id)
                recipients.append(inc.assignee_id if inc else None)
            notes.extend(
                self.notifier.notify(
                    session,
                    recipients,
                    kind="critical_alert",
                    severity=AlertSeverity.CRITICAL,
                    title=f"Critical alert {what}: {alert.title}",
                    body=alert.recommended_action,
                    link=f"/operations?tab=alerts&alert={alert.id}",
                    entity_type="alert",
                    entity_id=alert.id,
                )
            )

        for alert in changes.created:
            session.add(alert)
            audit(
                session,
                action="alert.raised",
                entity_type="alert",
                entity_id=alert.id,
                actor_id=None,
                machine=tags.get(alert.asset_id),
                rule=alert.rule,
                severity=alert.severity,
            )
            if alert.severity == AlertSeverity.CRITICAL:
                await critical(alert, "raised")
        for alert, old in changes.severity_changed:
            audit(
                session,
                action="alert.severity_changed",
                entity_type="alert",
                entity_id=alert.id,
                actor_id=None,
                severity=(old, alert.severity),
            )
            if alert.severity == AlertSeverity.CRITICAL:
                await critical(alert, "escalated")
        for alert in changes.resolved:
            audit(
                session,
                action="alert.resolved",
                entity_type="alert",
                entity_id=alert.id,
                actor_id=None,
                resolution="condition_cleared",
            )
            if alert.incident_id is not None:
                session.add(
                    IncidentEvent(
                        id=uuid.uuid4(),
                        incident_id=alert.incident_id,
                        at=now,
                        kind="alert_resolved",
                        note=f"Alert cleared automatically: {alert.title}",
                        data={"alert_id": str(alert.id)},
                    )
                )
        notes += await self._maintenance_due(session, now, tags)
        return changes, notes

    async def _maintenance_due(
        self, session: AsyncSession, now: datetime, tags: dict[uuid.UUID, str]
    ) -> list[Notification]:
        due = list(
            await session.scalars(
                select(WorkOrder).where(
                    WorkOrder.status.in_([WorkOrderStatus.PENDING, WorkOrderStatus.SCHEDULED]),
                    WorkOrder.due_at.is_not(None),
                    WorkOrder.due_at <= now + self.maintenance_notice,
                    WorkOrder.due_notified_at.is_(None),
                )
            )
        )
        notes: list[Notification] = []
        technicians: dict[uuid.UUID, list[uuid.UUID]] = {}
        for wo in due:
            if wo.assignee_id is not None:
                recipients: list[uuid.UUID | None] = [wo.assignee_id]
            else:
                if wo.asset_id not in technicians:
                    technicians[wo.asset_id] = await self.notifier.technicians(session, wo.asset_id)
                recipients = list(technicians[wo.asset_id])
            assert wo.due_at is not None
            overdue = wo.due_at <= now
            notes += self.notifier.notify(
                session,
                recipients,
                kind="maintenance_overdue" if overdue else "maintenance_due",
                severity=AlertSeverity.HIGH if overdue else AlertSeverity.WARNING,
                title=(
                    f"WO-{wo.number} {'overdue' if overdue else 'due soon'}: {wo.title}"
                    f" ({tags.get(wo.asset_id, 'machine')})"
                ),
                body=f"Due {wo.due_at:%Y-%m-%d %H:%M} UTC. {wo.recommended_action}",
                link=f"/maintenance/{wo.id}",
                entity_type="work_order",
                entity_id=wo.id,
            )
            wo.due_notified_at = now
        return notes

    async def run_forever(self, interval_s: float) -> None:
        while True:
            try:
                await self.evaluate()
                beat("alerts")
            except Exception:  # never let alerting stop on one bad cycle
                logger.exception("Alert evaluation failed")
            await asyncio.sleep(interval_s)
