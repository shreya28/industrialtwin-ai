"""Migration 0005: ``minute_aggregates`` (SQL) is the same definition as the ML package's
``aggregate_minutes`` (pandas), and live inference reads complete minutes through it."""

from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
from httpx import AsyncClient
from industrialtwin_ml.minutes import MINUTE_COLUMNS, aggregate_minutes
from sqlalchemy import text

from app.db.session import get_sessionmaker
from app.telemetry.runtime import TelemetryRuntime
from tests.telemetry_helpers import NORMAL, message, register_test_fleet, topic


async def _ingest(runtime: TelemetryRuntime, rows: list[dict[str, Any]]) -> None:
    for r in rows:
        values = {k: v for k, v in r.items() if k not in ("time", "sim_health")}
        await runtime.ingest.handle_message(
            topic("PMP-1"), message(at=r["time"], sim_health=r.get("sim_health"), **values)
        )
    await runtime.ingest.drain()


async def _sql(asset_id: Any, since: datetime | None, until: datetime | None) -> pd.DataFrame:
    async with get_sessionmaker()() as session:
        result = await session.execute(
            text("SELECT * FROM minute_aggregates(:a, :s, :u)"),
            {"a": asset_id, "s": since, "u": until},
        )
        frame = pd.DataFrame([dict(r) for r in result.mappings().all()])
    frame["minute"] = pd.to_datetime(frame["minute"], utc=True)
    return frame.set_index("minute")


async def test_sql_function_columns_are_the_shared_schema(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    async with get_sessionmaker()() as session:
        result = await session.execute(
            text("SELECT * FROM minute_aggregates(gen_random_uuid(), NULL, NULL)")
        )
        assert list(result.keys()) == ["minute", *MINUTE_COLUMNS]


async def test_sql_and_pandas_aggregation_agree(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    """Irregular sub-minute readings, a missing value, a single-reading minute and an
    in-progress minute: both implementations give the same minutes and statistics."""
    await register_test_fleet()
    rng = np.random.default_rng(3)
    now = datetime.now(UTC)
    start = now.replace(second=0, microsecond=0) - timedelta(minutes=6)
    times = sorted({start + timedelta(seconds=float(s)) for s in rng.uniform(0, 330, 120)})
    times.append(start + timedelta(minutes=5, seconds=40))  # a minute with one reading only
    rows = []
    for i, t in enumerate(times):
        values: dict[str, Any] = {k: v * (1 + rng.normal(0, 0.02)) for k, v in NORMAL.items()}
        if i == 7:
            values["temperature_c"] = None  # sensor dropout
        rows.append({"time": t, "sim_health": 0.9 - i / 1000, **values})
    await _ingest(fresh_runtime, rows)
    machine = next(m for m in fresh_runtime.registry.all() if m.machine_id == "PMP-1")

    until = now
    got = await _sql(machine.asset_id, start, until)
    raw = pd.DataFrame(rows).set_index("time")
    raw.index = pd.DatetimeIndex(raw.index)
    expected = aggregate_minutes(raw, since=start, until=until)
    numeric = [c for c in MINUTE_COLUMNS if c != "sim_scenario"]
    assert list(got.index) == list(expected.index)
    pd.testing.assert_frame_equal(
        got[numeric].astype(float),
        expected[numeric].astype(float),
        check_names=False,
        check_freq=False,
        rtol=1e-6,
    )


async def test_inference_reads_only_complete_minutes(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    await register_test_fleet()
    now = datetime.now(UTC)
    current = now.replace(second=0, microsecond=0)
    rows = [
        {"time": current - timedelta(seconds=30), **NORMAL},  # previous (complete) minute
        {"time": current + timedelta(microseconds=1), **NORMAL},  # in progress: excluded
    ]
    await _ingest(fresh_runtime, rows)
    machine = next(m for m in fresh_runtime.registry.all() if m.machine_id == "PMP-1")
    frame = await fresh_runtime.predictions._recent(
        machine.asset_id, max(now, current + timedelta(seconds=1)), timedelta(minutes=10)
    )
    assert list(frame.index) == [current - timedelta(minutes=1)]
    assert list(frame.columns) == MINUTE_COLUMNS
    assert frame.iloc[0]["n_readings"] == 1
