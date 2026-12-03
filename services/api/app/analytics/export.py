"""CSV exports of the analytics views.

Every export is built from the same response objects the dashboard renders (already rounded
by ``metrics.r``), so a CSV value always equals the value on screen. Text cells that a
spreadsheet would treat as a formula are prefixed with ``'``.
"""

import csv
import io
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from app.schemas.analytics import (
    AnalyticsReport,
    EnergyReport,
    OperationsReport,
    RecommendationOut,
)

FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str) and value.startswith(FORMULA_START):
        return "'" + value
    return value


def to_csv(header: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for row in rows:
        w.writerow([cell(v) for v in row])
    return buf.getvalue()


ENERGY_HEADER = (
    "level",
    "period_start",
    "period_end",
    "site_code",
    "site_name",
    "machine_tag",
    "machine_name",
    "machine_type",
    "energy_kwh",
    "avg_power_kw",
    "peak_power_kw",
    "coverage_pct",
    "share_pct",
    "kwh_per_running_hour",
    "load_pct",
    "running_hours",
    "data_source",
)


def energy_rows(rep: EnergyReport) -> list[list[Any]]:
    s = rep.scope
    rows: list[list[Any]] = []
    t = rep.totals
    rows.append(
        [
            "total",
            s.start,
            s.end,
            "",
            "",
            "",
            "",
            "",
            t.energy_kwh,
            t.avg_power_kw,
            t.peak_power_kw,
            t.coverage_pct,
            100.0 if t.energy_kwh else None,
            "",
            "",
            "",
            t.data_source,
        ]
    )
    for p in rep.series:
        rows.append(
            [
                "period",
                p.start,
                p.end,
                "",
                "",
                "",
                "",
                "",
                p.energy_kwh,
                p.avg_power_kw,
                p.peak_power_kw,
                p.coverage_pct,
                "",
                "",
                "",
                "",
                "",
            ]
        )
    for site in rep.by_site:
        rows.append(
            [
                "site",
                s.start,
                s.end,
                site.code,
                site.name,
                "",
                "",
                "",
                site.energy_kwh,
                site.avg_power_kw,
                site.peak_power_kw,
                site.coverage_pct,
                site.share_pct,
                "",
                "",
                "",
                site.data_source,
            ]
        )
    for m in rep.by_machine:
        rows.append(
            [
                "machine",
                s.start,
                s.end,
                m.site_code,
                "",
                m.tag,
                m.name,
                m.machine_type,
                m.energy_kwh,
                m.avg_power_kw,
                m.peak_power_kw,
                m.coverage_pct,
                m.share_pct,
                m.kwh_per_running_hour,
                m.load_pct,
                m.running_hours,
                m.data_source,
            ]
        )
    return rows


def energy_csv(rep: EnergyReport) -> str:
    return to_csv(ENERGY_HEADER, energy_rows(rep))


OPS_HEADER = (
    "level",
    "period_start",
    "period_end",
    "site_code",
    "machine_tag",
    "machine_name",
    "machine_type",
    "observed_hours",
    "uptime_hours",
    "downtime_hours",
    "running_hours",
    "idle_hours",
    "availability_pct",
    "utilization_pct",
    "load_pct",
    "abnormal_hours",
    "avg_health_pct",
    "avg_degradation",
    "failures",
    "incidents_opened",
    "mtbf_hours",
    "mttr_hours",
    "work_orders_created",
    "work_orders_completed",
    "open_work_orders",
    "overdue_work_orders",
    "mean_repair_hours",
    "data_source",
)


def _fig_rel(f: Any, rel: Any) -> list[Any]:
    return [
        f.observed_hours,
        f.uptime_hours,
        f.downtime_hours,
        f.running_hours,
        f.idle_hours,
        f.availability_pct,
        f.utilization_pct,
        f.load_pct,
        f.abnormal_hours,
        f.avg_health_pct,
        "",
        rel.failures,
        rel.incidents_opened,
        rel.mtbf_hours,
        rel.mttr_hours,
        rel.work_orders_created,
        rel.work_orders_completed,
        rel.open_work_orders,
        rel.overdue_work_orders,
        rel.mean_repair_hours,
        f.data_source,
    ]


def operations_rows(rep: OperationsReport) -> list[list[Any]]:
    s = rep.scope
    rows: list[list[Any]] = [
        ["total", s.start, s.end, "", "", "", "", *_fig_rel(rep.totals, rep.reliability)]
    ]
    for p in rep.series:
        rows.append(
            [
                "period",
                p.start,
                p.end,
                "",
                "",
                "",
                "",
                "",
                "",
                p.downtime_hours,
                "",
                "",
                p.availability_pct,
                p.utilization_pct,
                "",
                p.abnormal_hours,
                p.avg_health_pct,
                p.avg_degradation,
                p.failures,
                "",
                "",
                "",
                "",
                p.work_orders_completed,
                "",
                "",
                "",
                "",
            ]
        )
    for site in rep.by_site:
        rows.append(
            [
                "site",
                s.start,
                s.end,
                site.code,
                "",
                "",
                "",
                *_fig_rel(site.figures, site.reliability),
            ]
        )
    for m in rep.by_machine:
        rows.append(
            [
                "machine",
                s.start,
                s.end,
                m.site_code,
                m.tag,
                m.name,
                m.machine_type,
                *_fig_rel(m.figures, m.reliability),
            ]
        )
    return rows


def operations_csv(rep: OperationsReport) -> str:
    return to_csv(OPS_HEADER, operations_rows(rep))


REC_HEADER = (
    "number",
    "status",
    "priority",
    "severity",
    "impact",
    "confidence",
    "site_code",
    "machine_tag",
    "kind",
    "title",
    "action",
    "rationale",
    "impact_detail",
    "simulated",
    "incident",
    "work_order",
    "first_detected_at",
    "last_detected_at",
    "decided_by",
    "decided_at",
    "status_note",
)


def recommendation_rows(recs: list[RecommendationOut]) -> list[list[Any]]:
    return [
        [
            f"AR-{x.number}",
            x.status.value,
            x.priority,
            x.severity,
            x.impact,
            x.confidence,
            x.site_code,
            x.tag,
            x.kind,
            x.title,
            x.action,
            x.rationale,
            x.impact_detail,
            x.simulated,
            f"INC-{x.incident.number}" if x.incident else "",
            f"WO-{x.work_order.number}" if x.work_order else "",
            x.first_detected_at,
            x.last_detected_at,
            x.decided_by,
            x.decided_at,
            x.status_note,
        ]
        for x in recs
    ]


def recommendations_csv(recs: list[RecommendationOut]) -> str:
    return to_csv(REC_HEADER, recommendation_rows(recs))


REPORT_HEADER = (
    "section",
    "level",
    "period_start",
    "period_end",
    "site_code",
    "machine_tag",
    "metric",
    "value",
)


def report_csv(rep: AnalyticsReport) -> str:
    """The whole report in one long table (one value per row), so it opens in any tool."""
    rows: list[list[Any]] = []

    def long(section: str, header: Sequence[str], table: list[list[Any]], keys: int) -> None:
        for row in table:
            level, start, end = row[0], row[1], row[2]
            site = row[3]
            tag = row[5] if section == "energy" else row[4]
            for name, value in zip(header[keys:], row[keys:], strict=True):
                if value not in ("", None):
                    rows.append([section, level, start, end, site, tag, name, value])

    long("energy", ENERGY_HEADER, energy_rows(rep.energy), 8)
    long("operations", OPS_HEADER, operations_rows(rep.operations), 7)
    for ins in rep.insights.insights:
        rows.append(
            [
                "insight",
                "machine",
                rep.scope.start,
                rep.scope.end,
                ins.site_code,
                ins.tag,
                ins.kind,
                f"[{ins.severity}] {ins.title}",
            ]
        )
    for x in rep.recommendations:
        rows.append(
            [
                "recommendation",
                "machine",
                "",
                "",
                x.site_code,
                x.tag,
                f"AR-{x.number}",
                f"[{x.status.value}] {x.title}",
            ]
        )
    return to_csv(REPORT_HEADER, rows)
