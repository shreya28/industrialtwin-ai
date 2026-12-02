"""Load machine history from PostgreSQL and shape it into per-life, per-minute frames."""

from dataclasses import dataclass, field
from datetime import datetime

import pandas as pd
from sqlalchemy import Engine, text

from industrialtwin_ml.config import LIFE_GAP_MIN, METRICS, RESAMPLE
from industrialtwin_ml.minutes import MINUTE_COLUMNS

# Metric -> sensor type carrying its operating limits (mirrors the API's mapping).
SENSOR_TYPE_BY_METRIC = {
    "temperature_c": "temperature",
    "vibration_mm_s": "vibration",
    "pressure_bar": "pressure",
    "current_a": "current",
    "power_kw": "power",
    "rpm": "speed",
    "utilization_pct": "utilization",
}

Limits = dict[str, dict[str, float | None]]


@dataclass
class MachineHistory:
    asset_id: str
    factory_id: str
    machine_id: str
    machine_type: str
    limits: Limits
    # One row per complete minute (``MINUTE_COLUMNS``) from the database, or raw rows for
    # synthetic data: both are turned into model inputs by ``to_minutely``.
    readings: pd.DataFrame = field(repr=False)


_MACHINES_SQL = text(
    """
    SELECT a.id::text AS asset_id, s.code AS factory_id, a.tag AS machine_id,
           a.asset_type AS machine_type
    FROM assets a JOIN sites s ON s.id = a.site_id
    WHERE (CAST(:factory AS text) IS NULL OR s.code = CAST(:factory AS text))
    ORDER BY s.code, a.tag
    """
)
_LIMITS_SQL = text(
    """
    SELECT sensor_type, warn_low, alarm_low, warn_high, alarm_high
    FROM sensors WHERE asset_id = CAST(:asset_id AS uuid) AND is_active
    ORDER BY tag
    """
)
# Training reads minutes through the same database function as live inference
# (``minute_aggregates``, API migration 0005), so both see one schema and one alignment.
_MINUTES_SQL = text(
    """
    SELECT * FROM minute_aggregates(
        CAST(:asset_id AS uuid), CAST(:since AS timestamptz), CAST(:until AS timestamptz)
    )
    """
)


def load_limits(engine: Engine, asset_id: str) -> Limits:
    limits: Limits = {}
    metric_by_type = {v: k for k, v in SENSOR_TYPE_BY_METRIC.items()}
    with engine.connect() as conn:
        for row in conn.execute(_LIMITS_SQL, {"asset_id": asset_id}).mappings():
            metric = metric_by_type.get(row["sensor_type"])
            if metric and metric not in limits:
                limits[metric] = {
                    k: (float(row[k]) if row[k] is not None else None)
                    for k in ("warn_low", "alarm_low", "warn_high", "alarm_high")
                }
    return limits


def load_readings(
    engine: Engine,
    asset_id: str,
    since: datetime | None = None,
    until: datetime | None = None,
) -> pd.DataFrame:
    """Complete one-minute aggregates of a machine (index ``minute``, ``MINUTE_COLUMNS``)."""
    with engine.connect() as conn:
        frame = pd.read_sql(
            _MINUTES_SQL,
            conn,
            params={"asset_id": asset_id, "since": since, "until": until},
            parse_dates=["minute"],
        )
    frame["minute"] = pd.to_datetime(frame["minute"], utc=True)
    frame = frame.set_index("minute")
    missing = [c for c in MINUTE_COLUMNS if c not in frame]
    if missing:
        raise RuntimeError(f"minute_aggregates() lacks columns {missing}: apply migration 0005")
    return frame[MINUTE_COLUMNS]


def load_histories(
    engine: Engine,
    factory_id: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> list[MachineHistory]:
    with engine.connect() as conn:
        machines = list(conn.execute(_MACHINES_SQL, {"factory": factory_id}).mappings())
    return [
        MachineHistory(
            asset_id=m["asset_id"],
            factory_id=m["factory_id"],
            machine_id=m["machine_id"],
            machine_type=m["machine_type"],
            limits=load_limits(engine, m["asset_id"]),
            readings=load_readings(engine, m["asset_id"], since, until),
        )
        for m in machines
    ]


def split_lives(readings: pd.DataFrame, gap_min: int = LIFE_GAP_MIN) -> list[pd.DataFrame]:
    """Split raw readings into machine lives at reporting gaps (maintenance)."""
    if readings.empty:
        return []
    gaps = readings.index.to_series().diff() > pd.Timedelta(minutes=gap_min)
    life_id = gaps.cumsum()
    return [part for _, part in readings.groupby(life_id, sort=True)]


def scenario_per_minute(readings: pd.DataFrame) -> pd.Series:
    """Simulator ground-truth fault label per minute (None = no fault). Labels only."""
    if "sim_scenario" not in readings:
        return pd.Series(None, index=readings.resample(RESAMPLE).size().index, dtype=object)
    return readings["sim_scenario"].resample(RESAMPLE).last()


def to_minutely(readings: pd.DataFrame) -> pd.DataFrame:
    """One value per metric per minute on a regular grid (missing minutes stay NaN): the
    **last reading of each minute**, the model input defined in ``minutes.py``. Identity for
    data that is already one row per minute (minute aggregates, historian history)."""
    metrics = readings[list(METRICS)].resample(RESAMPLE).last()
    if "sim_health" in readings:
        metrics["sim_health"] = readings["sim_health"].resample(RESAMPLE).last()
    return metrics
