# ruff: noqa: E501  (SQL text: long lines are clearer than wrapped SQL)
"""One-minute aggregation function shared by training and inference.

``minute_aggregates(asset, since, until)`` returns one row per *complete* minute
([t, t + 60 s), UTC) of a machine's raw readings, which stay untouched in
``machine_readings``. Per metric: the last reading (the model input), mean, min, max,
sample std and the within-minute rate of change, plus the row count and the simulator's
ground truth. The ML package's training loader and the API's live inference both call it,
so their inputs share one schema and one alignment (ml/industrialtwin_ml/minutes.py
defines the same thing for data outside the database; a test checks they agree).

Plain SQL (``date_bin`` is core PostgreSQL 14+), so it works with or without TimescaleDB.
The asset and time filters apply to the raw rows, so the (asset_id, time) index is used.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-01
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen text: never derive a migration from code that may change later.
CREATE_FUNCTION = """
CREATE FUNCTION minute_aggregates(p_asset uuid, p_since timestamptz, p_until timestamptz)
RETURNS TABLE (
    minute timestamptz,
    n_readings double precision,
    temperature_c double precision,
    temperature_c__mean double precision,
    temperature_c__min double precision,
    temperature_c__max double precision,
    temperature_c__std double precision,
    temperature_c__roc double precision,
    vibration_mm_s double precision,
    vibration_mm_s__mean double precision,
    vibration_mm_s__min double precision,
    vibration_mm_s__max double precision,
    vibration_mm_s__std double precision,
    vibration_mm_s__roc double precision,
    pressure_bar double precision,
    pressure_bar__mean double precision,
    pressure_bar__min double precision,
    pressure_bar__max double precision,
    pressure_bar__std double precision,
    pressure_bar__roc double precision,
    current_a double precision,
    current_a__mean double precision,
    current_a__min double precision,
    current_a__max double precision,
    current_a__std double precision,
    current_a__roc double precision,
    power_kw double precision,
    power_kw__mean double precision,
    power_kw__min double precision,
    power_kw__max double precision,
    power_kw__std double precision,
    power_kw__roc double precision,
    rpm double precision,
    rpm__mean double precision,
    rpm__min double precision,
    rpm__max double precision,
    rpm__std double precision,
    rpm__roc double precision,
    utilization_pct double precision,
    utilization_pct__mean double precision,
    utilization_pct__min double precision,
    utilization_pct__max double precision,
    utilization_pct__std double precision,
    utilization_pct__roc double precision,
    sim_health double precision,
    sim_scenario text
)
LANGUAGE sql STABLE PARALLEL SAFE AS $fn$
    SELECT
        date_bin('1 minute', r.time, TIMESTAMPTZ '2000-01-01') AS minute,
        count(*)::double precision,
        (array_agg(r.temperature_c ORDER BY r.time DESC) FILTER (WHERE r.temperature_c IS NOT NULL))[1],
        avg(r.temperature_c),
        min(r.temperature_c),
        max(r.temperature_c),
        stddev_samp(r.temperature_c),
        CASE WHEN count(r.temperature_c) >= 2 AND extract(epoch FROM max(r.time) FILTER (WHERE r.temperature_c IS NOT NULL) - min(r.time) FILTER (WHERE r.temperature_c IS NOT NULL)) / 60.0 > 0
                THEN ((array_agg(r.temperature_c ORDER BY r.time DESC) FILTER (WHERE r.temperature_c IS NOT NULL))[1] - (array_agg(r.temperature_c ORDER BY r.time ASC) FILTER (WHERE r.temperature_c IS NOT NULL))[1]) / (extract(epoch FROM max(r.time) FILTER (WHERE r.temperature_c IS NOT NULL) - min(r.time) FILTER (WHERE r.temperature_c IS NOT NULL)) / 60.0) END,
        (array_agg(r.vibration_mm_s ORDER BY r.time DESC) FILTER (WHERE r.vibration_mm_s IS NOT NULL))[1],
        avg(r.vibration_mm_s),
        min(r.vibration_mm_s),
        max(r.vibration_mm_s),
        stddev_samp(r.vibration_mm_s),
        CASE WHEN count(r.vibration_mm_s) >= 2 AND extract(epoch FROM max(r.time) FILTER (WHERE r.vibration_mm_s IS NOT NULL) - min(r.time) FILTER (WHERE r.vibration_mm_s IS NOT NULL)) / 60.0 > 0
                THEN ((array_agg(r.vibration_mm_s ORDER BY r.time DESC) FILTER (WHERE r.vibration_mm_s IS NOT NULL))[1] - (array_agg(r.vibration_mm_s ORDER BY r.time ASC) FILTER (WHERE r.vibration_mm_s IS NOT NULL))[1]) / (extract(epoch FROM max(r.time) FILTER (WHERE r.vibration_mm_s IS NOT NULL) - min(r.time) FILTER (WHERE r.vibration_mm_s IS NOT NULL)) / 60.0) END,
        (array_agg(r.pressure_bar ORDER BY r.time DESC) FILTER (WHERE r.pressure_bar IS NOT NULL))[1],
        avg(r.pressure_bar),
        min(r.pressure_bar),
        max(r.pressure_bar),
        stddev_samp(r.pressure_bar),
        CASE WHEN count(r.pressure_bar) >= 2 AND extract(epoch FROM max(r.time) FILTER (WHERE r.pressure_bar IS NOT NULL) - min(r.time) FILTER (WHERE r.pressure_bar IS NOT NULL)) / 60.0 > 0
                THEN ((array_agg(r.pressure_bar ORDER BY r.time DESC) FILTER (WHERE r.pressure_bar IS NOT NULL))[1] - (array_agg(r.pressure_bar ORDER BY r.time ASC) FILTER (WHERE r.pressure_bar IS NOT NULL))[1]) / (extract(epoch FROM max(r.time) FILTER (WHERE r.pressure_bar IS NOT NULL) - min(r.time) FILTER (WHERE r.pressure_bar IS NOT NULL)) / 60.0) END,
        (array_agg(r.current_a ORDER BY r.time DESC) FILTER (WHERE r.current_a IS NOT NULL))[1],
        avg(r.current_a),
        min(r.current_a),
        max(r.current_a),
        stddev_samp(r.current_a),
        CASE WHEN count(r.current_a) >= 2 AND extract(epoch FROM max(r.time) FILTER (WHERE r.current_a IS NOT NULL) - min(r.time) FILTER (WHERE r.current_a IS NOT NULL)) / 60.0 > 0
                THEN ((array_agg(r.current_a ORDER BY r.time DESC) FILTER (WHERE r.current_a IS NOT NULL))[1] - (array_agg(r.current_a ORDER BY r.time ASC) FILTER (WHERE r.current_a IS NOT NULL))[1]) / (extract(epoch FROM max(r.time) FILTER (WHERE r.current_a IS NOT NULL) - min(r.time) FILTER (WHERE r.current_a IS NOT NULL)) / 60.0) END,
        (array_agg(r.power_kw ORDER BY r.time DESC) FILTER (WHERE r.power_kw IS NOT NULL))[1],
        avg(r.power_kw),
        min(r.power_kw),
        max(r.power_kw),
        stddev_samp(r.power_kw),
        CASE WHEN count(r.power_kw) >= 2 AND extract(epoch FROM max(r.time) FILTER (WHERE r.power_kw IS NOT NULL) - min(r.time) FILTER (WHERE r.power_kw IS NOT NULL)) / 60.0 > 0
                THEN ((array_agg(r.power_kw ORDER BY r.time DESC) FILTER (WHERE r.power_kw IS NOT NULL))[1] - (array_agg(r.power_kw ORDER BY r.time ASC) FILTER (WHERE r.power_kw IS NOT NULL))[1]) / (extract(epoch FROM max(r.time) FILTER (WHERE r.power_kw IS NOT NULL) - min(r.time) FILTER (WHERE r.power_kw IS NOT NULL)) / 60.0) END,
        (array_agg(r.rpm ORDER BY r.time DESC) FILTER (WHERE r.rpm IS NOT NULL))[1],
        avg(r.rpm),
        min(r.rpm),
        max(r.rpm),
        stddev_samp(r.rpm),
        CASE WHEN count(r.rpm) >= 2 AND extract(epoch FROM max(r.time) FILTER (WHERE r.rpm IS NOT NULL) - min(r.time) FILTER (WHERE r.rpm IS NOT NULL)) / 60.0 > 0
                THEN ((array_agg(r.rpm ORDER BY r.time DESC) FILTER (WHERE r.rpm IS NOT NULL))[1] - (array_agg(r.rpm ORDER BY r.time ASC) FILTER (WHERE r.rpm IS NOT NULL))[1]) / (extract(epoch FROM max(r.time) FILTER (WHERE r.rpm IS NOT NULL) - min(r.time) FILTER (WHERE r.rpm IS NOT NULL)) / 60.0) END,
        (array_agg(r.utilization_pct ORDER BY r.time DESC) FILTER (WHERE r.utilization_pct IS NOT NULL))[1],
        avg(r.utilization_pct),
        min(r.utilization_pct),
        max(r.utilization_pct),
        stddev_samp(r.utilization_pct),
        CASE WHEN count(r.utilization_pct) >= 2 AND extract(epoch FROM max(r.time) FILTER (WHERE r.utilization_pct IS NOT NULL) - min(r.time) FILTER (WHERE r.utilization_pct IS NOT NULL)) / 60.0 > 0
                THEN ((array_agg(r.utilization_pct ORDER BY r.time DESC) FILTER (WHERE r.utilization_pct IS NOT NULL))[1] - (array_agg(r.utilization_pct ORDER BY r.time ASC) FILTER (WHERE r.utilization_pct IS NOT NULL))[1]) / (extract(epoch FROM max(r.time) FILTER (WHERE r.utilization_pct IS NOT NULL) - min(r.time) FILTER (WHERE r.utilization_pct IS NOT NULL)) / 60.0) END,
        (array_agg(r.sim_health ORDER BY r.time DESC) FILTER (WHERE r.sim_health IS NOT NULL))[1],
        (array_agg(r.sim_scenario ORDER BY r.time DESC) FILTER (WHERE r.sim_scenario IS NOT NULL))[1]::text
    FROM machine_readings r
    WHERE r.asset_id = p_asset
      AND (p_since IS NULL OR r.time >= date_bin('1 minute', p_since, TIMESTAMPTZ '2000-01-01'))
      AND r.time < date_bin('1 minute', coalesce(p_until, now()), TIMESTAMPTZ '2000-01-01')
    GROUP BY 1
    ORDER BY 1
$fn$
"""


def upgrade() -> None:
    op.execute(CREATE_FUNCTION)


def downgrade() -> None:
    op.execute("DROP FUNCTION minute_aggregates(uuid, timestamptz, timestamptz)")
