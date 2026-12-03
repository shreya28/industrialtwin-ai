"""15-minute rollups of machine telemetry (milestone 9).

Every analytics query reads ``machine_rollups``, never the raw readings table.

**How a bucket is computed** (``ROLLUP_SQL``): the raw readings of one machine are first
averaged per minute, then the minutes are summed into 15-minute buckets.

- *Duplicates*: ``(asset_id, time)`` is the primary key, so a redelivered message is stored
  once. Per-minute averaging also means a machine reporting every second and one reporting
  every 30 s both contribute one value per minute.
- *Gaps*: a minute without readings contributes nothing. Energy is **not** interpolated
  across gaps; ``minutes_reporting`` / ``power_minutes`` say how much of the bucket had data,
  and the API reports that as coverage.
- *Energy*: kWh = Σ (average kW of each minute with a power reading) / 60. A minute is
  therefore treated as drawing its average reported power for the whole minute.
- *Running*: a minute counts as running when its average speed is above zero or, for
  machines without a speed reading, its average power is above zero.
- *State*: each minute takes the most severe state any of its readings had.

**Incremental refresh** (``refresh``): readings carry ``received_at`` (insert time). Each
run finds readings received since the watermark (BRIN index), recomputes every bucket they
fall in from the raw readings (idempotent upsert), and advances the watermark. Late or
replayed readings with old timestamps therefore land in the right historical buckets. The
watermark trails the newest ``received_at`` by ``SAFETY`` so rows committed slightly out of
order are picked up by the next run.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.workers import beat
from app.db.session import get_sessionmaker
from app.models import AnalyticsJob
from app.models.analytics import ROLLUP_MINUTES

logger = logging.getLogger(__name__)

JOB = "rollups"
SAFETY = timedelta(minutes=2)
CHUNK = timedelta(days=2)  # raw rows recomputed per statement (bounds memory and lock time)
ORIGIN = "TIMESTAMPTZ '2000-01-01'"

ROLLUP_SQL = text(
    f"""
    INSERT INTO machine_rollups (
        asset_id, bucket, samples, minutes_reporting, minutes_running,
        power_sum_kw, power_minutes, power_peak_kw,
        utilization_sum, utilization_minutes, temperature_sum, temperature_minutes,
        vibration_sum, vibration_minutes,
        minutes_normal, minutes_degraded, minutes_warning, minutes_critical,
        health_sum, health_minutes, simulated_minutes, computed_at
    )
    SELECT
        asset_id,
        date_bin('{ROLLUP_MINUTES} minutes', minute, {ORIGIN}) AS bucket,
        sum(n)::int,
        count(*)::int,
        count(*) FILTER (WHERE coalesce(rpm > 0, p > 0))::int,
        coalesce(sum(p), 0), count(p)::int, max(p),
        coalesce(sum(u), 0), count(u)::int,
        coalesce(sum(t), 0), count(t)::int,
        coalesce(sum(v), 0), count(v)::int,
        count(*) FILTER (WHERE worst = 0)::int,
        count(*) FILTER (WHERE worst = 1)::int,
        count(*) FILTER (WHERE worst = 2)::int,
        count(*) FILTER (WHERE worst = 3)::int,
        coalesce(sum(h), 0), count(h)::int,
        count(*) FILTER (WHERE sim)::int,
        now()
    FROM (
        SELECT
            asset_id,
            date_bin('1 minute', time, {ORIGIN}) AS minute,
            count(*) AS n,
            avg(power_kw) AS p,
            avg(utilization_pct) AS u,
            avg(temperature_c) AS t,
            avg(vibration_mm_s) AS v,
            avg(rpm) AS rpm,
            max(CASE state WHEN 'critical' THEN 3 WHEN 'warning' THEN 2
                           WHEN 'degraded' THEN 1 ELSE 0 END) AS worst,
            avg(sim_health) AS h,
            bool_or(sim_health IS NOT NULL OR sim_scenario IS NOT NULL) AS sim
        FROM machine_readings
        WHERE asset_id = :asset AND time >= :start AND time < :end
        GROUP BY asset_id, minute
    ) per_minute
    GROUP BY asset_id, bucket
    ON CONFLICT (asset_id, bucket) DO UPDATE SET
        samples = EXCLUDED.samples,
        minutes_reporting = EXCLUDED.minutes_reporting,
        minutes_running = EXCLUDED.minutes_running,
        power_sum_kw = EXCLUDED.power_sum_kw,
        power_minutes = EXCLUDED.power_minutes,
        power_peak_kw = EXCLUDED.power_peak_kw,
        utilization_sum = EXCLUDED.utilization_sum,
        utilization_minutes = EXCLUDED.utilization_minutes,
        temperature_sum = EXCLUDED.temperature_sum,
        temperature_minutes = EXCLUDED.temperature_minutes,
        vibration_sum = EXCLUDED.vibration_sum,
        vibration_minutes = EXCLUDED.vibration_minutes,
        minutes_normal = EXCLUDED.minutes_normal,
        minutes_degraded = EXCLUDED.minutes_degraded,
        minutes_warning = EXCLUDED.minutes_warning,
        minutes_critical = EXCLUDED.minutes_critical,
        health_sum = EXCLUDED.health_sum,
        health_minutes = EXCLUDED.health_minutes,
        simulated_minutes = EXCLUDED.simulated_minutes,
        computed_at = EXCLUDED.computed_at
    """  # noqa: S608 (constants only; values are bound parameters)
)

DIRTY_SQL = text(
    """
    SELECT asset_id, min(time) AS first, max(time) AS last, max(received_at) AS newest
    FROM machine_readings
    WHERE received_at > :since
    GROUP BY asset_id
    """
)


def bucket_floor(at: datetime) -> datetime:
    """Start of the 15-minute bucket containing ``at`` (UTC, aligned like ``date_bin``)."""
    at = at.astimezone(UTC)
    return at.replace(minute=at.minute - at.minute % ROLLUP_MINUTES, second=0, microsecond=0)


async def rollup_range(
    session: AsyncSession, asset_id: uuid.UUID, start: datetime, end: datetime
) -> int:
    """Recompute every bucket of one machine overlapping ``[start, end)``.

    Returns the number of statements run."""
    cursor, stop = bucket_floor(start), bucket_floor(end) + timedelta(minutes=ROLLUP_MINUTES)
    statements = 0
    while cursor < stop:
        upto = min(cursor + CHUNK, stop)
        await session.execute(ROLLUP_SQL, {"asset": asset_id, "start": cursor, "end": upto})
        statements += 1
        cursor = upto
    return statements


async def refresh(session: AsyncSession, *, now: datetime | None = None) -> dict[str, object]:
    """Roll up everything received since the last run. Safe to run concurrently with ingest
    (upserts) and idempotent; the caller commits."""
    now = now or datetime.now(UTC)
    job = await session.get(AnalyticsJob, JOB, with_for_update=True)
    if job is None:
        job = AnalyticsJob(name=JOB, watermark=None, details={})
        session.add(job)
        await session.flush()
    since = job.watermark or datetime(1970, 1, 1, tzinfo=UTC)
    dirty = (await session.execute(DIRTY_SQL, {"since": since})).all()
    newest = since
    machines = 0
    for asset_id, first, last, received in dirty:
        await rollup_range(session, asset_id, first, last)
        newest = max(newest, received)
        machines += 1
    if dirty:
        job.watermark = max(since, newest - SAFETY)
    job.last_run_at = now
    job.details = {"machines": machines}
    return {"machines": machines, "watermark": job.watermark}


async def freshness(session: AsyncSession) -> datetime | None:
    """Time up to which the rollups include every reading that had arrived."""
    job = await session.get(AnalyticsJob, JOB)
    return job.last_run_at if job else None


class RollupJob:
    """Runs ``refresh`` periodically inside the API process."""

    def __init__(self, interval_s: float) -> None:
        self.interval_s = interval_s

    async def run_once(self) -> None:
        async with get_sessionmaker()() as session:
            result = await refresh(session)
            await session.commit()
        if result["machines"]:
            logger.debug("Analytics rollups refreshed for %s machine(s)", result["machines"])

    async def run_forever(self) -> None:
        while True:
            try:
                await self.run_once()
                beat("analytics-rollups")
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Analytics rollup refresh failed; retrying next cycle")
            await asyncio.sleep(self.interval_s)
