"""Aggregations over ``machine_rollups`` shared by every analytics view.

``Agg`` holds additive sums, so machines, periods and sites combine exactly; averages are
always ratios of sums (never averages of averages).

Definitions (see docs/ANALYTICS.md):

- *observed time*: from the machine's first stored reading (or the range start, if later)
  to the range end (or the latest rollup refresh, if earlier). Time before a machine ever
  reported is not counted against it.
- *uptime*: minutes with at least one reading; *downtime* = observed - uptime (no
  telemetry: offline, stopped or disconnected; a production schedule would be needed to
  tell planned from unplanned stops).
- *availability* = uptime / observed; *time utilisation* = running minutes / uptime;
  *load* = mean reported ``utilization_pct`` over reporting minutes.
- *energy* = Σ per-minute average kW / 60 (kWh) over minutes with a power reading;
  *coverage* = minutes with power / observed minutes.
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.rollup import freshness
from app.analytics.scope import Granularity, Scope


@dataclass
class Agg:
    samples: int = 0
    reporting: int = 0
    running: int = 0
    power_sum: float = 0.0
    power_minutes: int = 0
    power_peak: float | None = None
    util_sum: float = 0.0
    util_minutes: int = 0
    temp_sum: float = 0.0
    temp_minutes: int = 0
    vib_sum: float = 0.0
    vib_minutes: int = 0
    normal: int = 0
    degraded: int = 0
    warning: int = 0
    critical: int = 0
    health_sum: float = 0.0
    health_minutes: int = 0
    simulated: int = 0
    observed: float = 0.0  # minutes (not from the rollups; see ``observed_minutes``)

    def add(self, other: "Agg") -> "Agg":
        for f in fields(self):
            a, b = getattr(self, f.name), getattr(other, f.name)
            if f.name == "power_peak":
                setattr(self, f.name, b if a is None else a if b is None else max(a, b))
            else:
                setattr(self, f.name, a + b)
        return self

    # --- derived -------------------------------------------------------------------------
    @property
    def energy_kwh(self) -> float:
        return self.power_sum / 60.0

    @property
    def avg_power_kw(self) -> float | None:
        return self.power_sum / self.power_minutes if self.power_minutes else None

    @property
    def load_pct(self) -> float | None:
        return self.util_sum / self.util_minutes if self.util_minutes else None

    @property
    def avg_temperature(self) -> float | None:
        return self.temp_sum / self.temp_minutes if self.temp_minutes else None

    @property
    def avg_vibration(self) -> float | None:
        return self.vib_sum / self.vib_minutes if self.vib_minutes else None

    @property
    def avg_health(self) -> float | None:
        return self.health_sum / self.health_minutes if self.health_minutes else None

    @property
    def downtime(self) -> float:
        return max(0.0, self.observed - self.reporting)

    @property
    def idle(self) -> int:
        return max(0, self.reporting - self.running)

    @property
    def abnormal(self) -> int:
        return self.warning + self.critical

    def pct(self, part: float, whole: float) -> float | None:
        return 100.0 * part / whole if whole > 0 else None

    @property
    def availability_pct(self) -> float | None:
        return self.pct(min(self.reporting, self.observed), self.observed)

    @property
    def utilization_pct(self) -> float | None:
        return self.pct(self.running, self.reporting)

    @property
    def coverage_pct(self) -> float | None:
        return self.pct(min(self.power_minutes, self.observed), self.observed)

    @property
    def kwh_per_running_hour(self) -> float | None:
        return self.energy_kwh / (self.running / 60.0) if self.running else None

    @property
    def data_source(self) -> str:
        if self.reporting == 0:
            return "none"
        if self.simulated >= self.reporting:
            return "simulated"
        return "real" if self.simulated == 0 else "mixed"


ROW_FIELDS = (
    "samples, reporting, running, power_sum, power_minutes, power_peak, util_sum, "
    "util_minutes, temp_sum, temp_minutes, vib_sum, vib_minutes, normal, degraded, warning, "
    "critical, health_sum, health_minutes, simulated"
)
SUMS = """
    sum(samples)::int, sum(minutes_reporting)::int, sum(minutes_running)::int,
    sum(power_sum_kw), sum(power_minutes)::int, max(power_peak_kw),
    sum(utilization_sum), sum(utilization_minutes)::int,
    sum(temperature_sum), sum(temperature_minutes)::int,
    sum(vibration_sum), sum(vibration_minutes)::int,
    sum(minutes_normal)::int, sum(minutes_degraded)::int,
    sum(minutes_warning)::int, sum(minutes_critical)::int,
    sum(health_sum), sum(health_minutes)::int, sum(simulated_minutes)::int
"""

SERIES_SQL = f"""
    SELECT asset_id,
           (date_trunc(:granularity, bucket AT TIME ZONE :tz) AT TIME ZONE :tz) AS period,
           {SUMS}
    FROM machine_rollups
    WHERE asset_id = ANY(:ids) AND bucket >= :start AND bucket < :end
    GROUP BY asset_id, period
"""  # noqa: S608 (constant SQL; values are bound)

# First reading per machine: one primary-key index probe each.
FIRST_DATA_SQL = """
    SELECT a.id, (SELECT min(r.time) FROM machine_readings r WHERE r.asset_id = a.id)
    FROM unnest(CAST(:ids AS uuid[])) AS a(id)
"""


def _agg(row: Any) -> Agg:
    values: list[Any] = [v if v is not None else (None if i == 5 else 0) for i, v in enumerate(row)]
    return Agg(*values)


def next_period(start: datetime, granularity: Granularity, tz: str) -> datetime:
    """End of the period that begins at ``start`` (a period boundary in ``tz``)."""
    if granularity == "hour":
        return start + timedelta(hours=1)
    zone = ZoneInfo(tz)
    local = start.astimezone(zone).replace(tzinfo=None)
    if granularity == "day":
        nxt = local + timedelta(days=1)
    elif granularity == "week":
        nxt = local + timedelta(days=7)
    else:
        nxt = local.replace(year=local.year + local.month // 12, month=local.month % 12 + 1)
    return nxt.replace(tzinfo=zone).astimezone(UTC)


def period_floor(at: datetime, granularity: Granularity, tz: str) -> datetime:
    zone = ZoneInfo(tz)
    local = at.astimezone(zone).replace(tzinfo=None)
    if granularity == "hour":
        local = local.replace(minute=0, second=0, microsecond=0)
    elif granularity == "day":
        local = local.replace(hour=0, minute=0, second=0, microsecond=0)
    elif granularity == "week":
        local = (local - timedelta(days=local.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    else:
        local = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return local.replace(tzinfo=zone).astimezone(UTC)


def periods(scope: Scope) -> list[tuple[datetime, datetime]]:
    """Every period touching the range, clipped to it."""
    out: list[tuple[datetime, datetime]] = []
    cursor = period_floor(scope.start, scope.granularity, scope.timezone)
    while cursor < scope.end:
        nxt = next_period(cursor, scope.granularity, scope.timezone)
        out.append((max(cursor, scope.start), min(nxt, scope.end)))
        cursor = nxt
    return out


def overlap_minutes(a0: datetime, a1: datetime, b0: datetime, b1: datetime) -> float:
    return max(0.0, (min(a1, b1) - max(a0, b0)).total_seconds() / 60.0)


@dataclass
class Collected:
    scope: Scope
    through: datetime  # data considered complete up to here
    first_data: dict[uuid.UUID, datetime | None]
    periods: list[tuple[datetime, datetime]]
    #: (machine, period start) -> sums, with ``observed`` filled in
    cells: dict[tuple[uuid.UUID, datetime], Agg]

    def machine(self, mid: uuid.UUID) -> Agg:
        out = Agg()
        for p0, _ in self.periods:
            out.add(self.cells[(mid, p0)])
        return out

    def period(self, p0: datetime, ids: list[uuid.UUID] | None = None) -> Agg:
        out = Agg()
        for mid in ids if ids is not None else self.scope.ids:
            out.add(self.cells[(mid, p0)])
        return out

    def total(self, ids: list[uuid.UUID] | None = None) -> Agg:
        out = Agg()
        for mid in ids if ids is not None else self.scope.ids:
            out.add(self.machine(mid))
        return out

    def by_site(self) -> dict[uuid.UUID, list[uuid.UUID]]:
        groups: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
        for m in self.scope.machines:
            groups[m.site_id].append(m.id)
        return groups


async def collect(session: AsyncSession, scope: Scope, *, now: datetime | None = None) -> Collected:
    now = now or datetime.now(UTC)
    refreshed = await freshness(session)
    through = min(scope.end, now, refreshed or now)
    ids = scope.ids
    first: dict[uuid.UUID, datetime | None] = {}
    raw: dict[tuple[uuid.UUID, datetime], Agg] = {}
    if ids:
        first = {mid: at for mid, at in await session.execute(text(FIRST_DATA_SQL), {"ids": ids})}
        rows = await session.execute(
            text(SERIES_SQL),
            {
                "ids": ids,
                "start": scope.start,
                "end": scope.end,
                "granularity": scope.granularity,
                "tz": scope.timezone,
            },
        )
        for row in rows:
            raw[(row[0], row[1].astimezone(UTC))] = _agg(row[2:])
    plist = periods(scope)
    # The first period may start before the range (it is clipped); align keys to it.
    starts = {period_floor(p0, scope.granularity, scope.timezone): p0 for p0, _ in plist}
    cells: dict[tuple[uuid.UUID, datetime], Agg] = {}
    for mid in ids:
        f = first.get(mid)
        for p0, p1 in plist:
            cells[(mid, p0)] = Agg()
            if f is not None:
                cells[(mid, p0)].observed = overlap_minutes(p0, p1, f, through)
    for (mid, key), agg in raw.items():
        start = starts.get(key)
        if start is None:
            continue
        agg.observed = cells[(mid, start)].observed
        cells[(mid, start)] = agg
    return Collected(scope, through, first, plist, cells)


def r(value: float | None, digits: int = 1) -> float | None:
    """Rounding used everywhere a value is shown or exported, so they always agree."""
    return None if value is None else round(value, digits)


def hours(minutes: float) -> float:
    return round(minutes / 60.0, 2)


__all__ = [
    "ROW_FIELDS",
    "Agg",
    "Collected",
    "collect",
    "hours",
    "next_period",
    "overlap_minutes",
    "period_floor",
    "periods",
    "r",
]
