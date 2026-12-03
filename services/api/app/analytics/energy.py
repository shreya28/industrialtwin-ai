"""Energy intelligence: consumption per period, site and machine, load profile and peaks.

All figures come from ``machine_rollups`` (see ``app/analytics/rollup.py`` for how raw
readings become per-minute averages). Nothing is extrapolated: when telemetry is missing,
energy is lower and ``coverage_pct`` says by how much the data falls short.
"""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.metrics import Agg, Collected, r
from app.analytics.scope import Scope
from app.schemas.analytics import (
    EnergyFigures,
    EnergyMachine,
    EnergyPeriod,
    EnergyReport,
    EnergySite,
    HourProfile,
    PeakHour,
    ScopeOut,
    SiteBrief,
)

ASSUMPTIONS = [
    "Energy (kWh) = Σ over minutes with a power reading of the minute's average kW ÷ 60. "
    "Each minute is assumed to draw its average reported power throughout.",
    "Gaps are not filled: minutes without telemetry add no energy. Coverage = minutes with a "
    "power reading ÷ observed minutes (from the machine's first reading).",
    "Readings are averaged per minute first, so duplicates and different sampling rates "
    "weigh each minute once.",
    "Peak power is the highest 1-minute average, not an instantaneous maximum.",
    "Power is what the machine (or the simulator) reports; it is not a utility meter "
    "reading, and no tariff is applied, so cost is not calculated.",
]

HOURLY_SQL = """
    SELECT (date_trunc('hour', bucket AT TIME ZONE :tz) AT TIME ZONE :tz) AS hour,
           sum(power_sum_kw) / 60.0 AS kwh
    FROM machine_rollups
    WHERE asset_id = ANY(:ids) AND bucket >= :start AND bucket < :end
    GROUP BY hour
"""


def scope_out(scope: Scope, data: Collected) -> ScopeOut:
    sites: dict[str, SiteBrief] = {}
    for m in scope.machines:
        sites.setdefault(
            str(m.site_id), SiteBrief(id=m.site_id, code=m.site_code, name=m.site_name)
        )
    return ScopeOut(
        start=scope.start,
        end=scope.end,
        granularity=scope.granularity,
        timezone=scope.timezone,
        sites=list(sites.values()),
        machines=len(scope.machines),
        data_through=data.through,
        notes=list(scope.notes),
    )


def figures(agg: Agg) -> EnergyFigures:
    return EnergyFigures(
        energy_kwh=r(agg.energy_kwh, 2) or 0.0,
        avg_power_kw=r(agg.avg_power_kw, 2),
        peak_power_kw=r(agg.power_peak, 2),
        coverage_pct=r(agg.coverage_pct),
        data_source=agg.data_source,
    )


def share(part: float, total: float) -> float | None:
    return r(100.0 * part / total) if total > 0 else None


async def hourly_energy(session: AsyncSession, scope: Scope) -> list[tuple[datetime, float]]:
    if not scope.ids:
        return []
    rows = await session.execute(
        text(HOURLY_SQL),
        {"ids": scope.ids, "start": scope.start, "end": scope.end, "tz": scope.timezone},
    )
    return [(h.astimezone(UTC), float(kwh or 0.0)) for h, kwh in rows]


def hour_profile(
    scope: Scope, hourly: list[tuple[datetime, float]], until: datetime
) -> list[HourProfile]:
    """Average fleet power by local hour of day: energy in that hour across the range ÷ the
    number of such hours in the range (only hours after data began count)."""
    zone = ZoneInfo(scope.timezone)
    energy: dict[int, float] = defaultdict(float)
    for at, kwh in hourly:
        energy[at.astimezone(zone).hour] += kwh
    first = min((at for at, _ in hourly), default=None)
    occurrences: dict[int, int] = defaultdict(int)
    if first is not None:
        cursor = first
        while cursor < until:
            occurrences[cursor.astimezone(zone).hour] += 1
            cursor += timedelta(hours=1)
    return [
        HourProfile(
            hour=h,
            avg_power_kw=r(energy[h] / occurrences[h], 2) if occurrences[h] else None,
            energy_kwh=r(energy[h], 2) or 0.0,
        )
        for h in range(24)
    ]


async def energy_report(session: AsyncSession, scope: Scope, data: Collected) -> EnergyReport:
    total = data.total()
    total_kwh = total.energy_kwh
    groups = data.by_site()
    series = []
    for p0, p1 in data.periods:
        agg = data.period(p0)
        series.append(
            EnergyPeriod(
                start=p0,
                end=p1,
                energy_kwh=r(agg.energy_kwh, 2) or 0.0,
                avg_power_kw=r(agg.avg_power_kw, 2),
                peak_power_kw=r(agg.power_peak, 2),
                coverage_pct=r(agg.coverage_pct),
            )
        )
    by_site = []
    for sid, ids in groups.items():
        m0 = next(m for m in scope.machines if m.site_id == sid)
        agg = data.total(ids)
        by_site.append(
            EnergySite(
                id=sid,
                code=m0.site_code,
                name=m0.site_name,
                machines=len(ids),
                share_pct=share(agg.energy_kwh, total_kwh),
                series_kwh=[r(data.period(p0, ids).energy_kwh, 2) or 0.0 for p0, _ in data.periods],
                **figures(agg).model_dump(),
            )
        )
    by_site.sort(key=lambda s: s.energy_kwh, reverse=True)
    by_machine = []
    for m in scope.machines:
        agg = data.machine(m.id)
        avg = agg.avg_power_kw
        by_machine.append(
            EnergyMachine(
                machine_id=m.id,
                tag=m.tag,
                name=m.name,
                machine_type=m.machine_type,
                site_id=m.site_id,
                site_code=m.site_code,
                share_pct=share(agg.energy_kwh, total_kwh),
                kwh_per_running_hour=r(agg.kwh_per_running_hour, 2),
                load_pct=r(agg.load_pct),
                running_hours=round(agg.running / 60.0, 2),
                rated_power_kw=m.rated_power_kw,
                avg_power_pct_of_rated=(
                    r(100.0 * avg / m.rated_power_kw)
                    if avg is not None and m.rated_power_kw
                    else None
                ),
                **figures(agg).model_dump(),
            )
        )
    by_machine.sort(key=lambda x: x.energy_kwh, reverse=True)
    hourly = await hourly_energy(session, scope)
    peaks = sorted(hourly, key=lambda x: x[1], reverse=True)[:5]
    return EnergyReport(
        scope=scope_out(scope, data),
        totals=figures(total),
        series=series,
        by_site=by_site,
        by_machine=by_machine,
        hourly_profile=hour_profile(scope, hourly, data.through),
        peak_hours=[
            PeakHour(start=at, energy_kwh=r(kwh, 2) or 0.0) for at, kwh in peaks if kwh > 0
        ],
        assumptions=ASSUMPTIONS,
    )
