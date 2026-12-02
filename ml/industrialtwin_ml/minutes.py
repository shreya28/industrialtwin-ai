"""One-minute aggregation: the single definition shared by training and inference.

Raw readings are kept as they arrive (``machine_readings``: one row per message, ~1 Hz for
live machines, one per simulated minute for historian history). Everything downstream
works on **minutes**, produced by exactly one definition, implemented twice:

- the PostgreSQL function ``minute_aggregates(asset, since, until)`` (API migration 0005),
  used by the training loader *and* by live inference, so their inputs share one schema;
- ``aggregate_minutes`` below, the pandas twin for data that is not in the database
  (synthetic histories, tests). A database test checks the two give identical results.

Per sensor and minute:

- ``<metric>``: the **last reading of the minute**. This is the model input. It means the
  same at any sampling rate: one sample, whether the minute held 1 reading (historian) or
  59 (live). A *mean* does not: averaging 59 readings is far less noisy than one, which is
  the training/serving skew found in milestone 5.
- ``<metric>__mean``, ``__min``, ``__max``, ``__std`` (sample std), ``__roc`` (rate of change
  within the minute: (last - first) / elapsed minutes). These describe *within-minute*
  behaviour and exist only when a minute holds several readings: they feed the
  high-frequency path (``highfreq.py``). Models can only learn from them once training
  history is itself sub-minute (historian ``--step-s``), so the existing models do not use
  them.
- ``n_readings``: raw rows in the minute.

Alignment: a minute is the half-open interval [t, t + 60 s) in UTC (``date_bin`` with origin
2000-01-01, identical to ``Timestamp.floor("1min")``). Only **complete** minutes are
returned: minutes at or after the minute containing ``until`` (default: now) are excluded,
because a partial minute would be aggregated from fewer readings than its training
counterparts. ``since`` is floored to its minute for the same reason.
"""

from datetime import UTC, datetime

import numpy as np
import pandas as pd

from industrialtwin_ml.config import METRICS

AGGREGATION_SCHEMA = 1
STATS: tuple[str, ...] = ("mean", "min", "max", "std", "roc")


def minute_columns() -> list[str]:
    return [
        "n_readings",
        *[c for m in METRICS for c in (m, *(f"{m}__{s}" for s in STATS))],
        "sim_health",
        "sim_scenario",
    ]


#: Column order of ``minute_aggregates`` / ``aggregate_minutes`` (index: ``minute``).
MINUTE_COLUMNS: list[str] = minute_columns()


def _floor(ts: datetime | pd.Timestamp) -> pd.Timestamp:
    t = pd.Timestamp(ts)
    t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    return t.floor("1min")


def aggregate_minutes(
    raw: pd.DataFrame,
    since: datetime | pd.Timestamp | None = None,
    until: datetime | pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Raw readings (DatetimeIndex, metric columns, optional ``sim_health``/``sim_scenario``)
    -> one row per complete minute, columns ``MINUTE_COLUMNS``."""
    frame = raw.sort_index()
    index = pd.DatetimeIndex(frame.index)
    # Minutes are UTC minutes, whatever zone the readings arrive in.
    frame = frame.tz_localize("UTC") if index.tz is None else frame.tz_convert("UTC")
    end = _floor(until if until is not None else datetime.now(UTC))
    frame = frame[frame.index < end]
    if since is not None:
        frame = frame[frame.index >= _floor(since)]
    if frame.empty:
        return pd.DataFrame(
            columns=MINUTE_COLUMNS, index=pd.DatetimeIndex([], tz="UTC", name="minute")
        )
    bucket = pd.DatetimeIndex(frame.index).floor("1min")
    groups = frame.groupby(bucket)
    out: dict[str, pd.Series] = {"n_readings": groups.size().astype(float)}
    t = pd.Series(frame.index, index=frame.index)
    for m in METRICS:
        values = frame[m].astype(float) if m in frame else pd.Series(np.nan, index=frame.index)
        valid = values.notna()
        g = values.groupby(bucket)
        out[m] = g.last()  # last non-null reading of the minute
        out[f"{m}__mean"] = g.mean()
        out[f"{m}__min"] = g.min()
        out[f"{m}__max"] = g.max()
        out[f"{m}__std"] = g.std(ddof=1)
        tv = t[valid].groupby(bucket[valid])
        first_v = values[valid].groupby(bucket[valid]).first()
        span = (tv.max() - tv.min()).dt.total_seconds() / 60.0
        roc = (out[m].reindex(span.index) - first_v) / span.where(span > 0)
        out[f"{m}__roc"] = roc.reindex(out[m].index)
    for col in ("sim_health", "sim_scenario"):
        out[col] = (
            frame[col].groupby(bucket).last()
            if col in frame
            else pd.Series(None, index=out["n_readings"].index, dtype=object)
        )
    result = pd.DataFrame(out)[MINUTE_COLUMNS]
    result.index = pd.DatetimeIndex(result.index, name="minute")
    return result


def model_inputs(minutes: pd.DataFrame) -> pd.DataFrame:
    """The columns models are trained on: one value per metric per minute (+ ground truth
    columns when present, which models never use as features)."""
    cols = [c for c in (*METRICS, "sim_health", "sim_scenario") if c in minutes]
    return minutes[cols]
