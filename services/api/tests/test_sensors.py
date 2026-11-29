import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import insert, text
from sqlalchemy.exc import IntegrityError

from app.db.session import get_engine
from app.models import SensorReading
from tests.conftest import make_asset, make_sensor, make_site

URL = "/api/v1/sensors"


async def _asset(c: AsyncClient) -> dict[str, Any]:
    site = await make_site(c)
    return await make_asset(c, site["id"])


async def _insert_readings(sensor_id: str, points: list[tuple[datetime, float]]) -> None:
    rows = [{"sensor_id": uuid.UUID(sensor_id), "time": t, "value": v} for t, v in points]
    async with get_engine().begin() as conn:
        await conn.execute(insert(SensorReading), rows)


async def test_create_and_read(db_client: AsyncClient) -> None:
    asset = await _asset(db_client)
    sensor = await make_sensor(db_client, asset["id"], warn_high=4.5, alarm_high=7.1)
    assert sensor["tag"] == "VIB-DE"
    assert sensor["is_active"] is True
    assert (sensor["warn_high"], sensor["alarm_high"]) == (4.5, 7.1)
    assert (await db_client.get(f"{URL}/{sensor['id']}")).json() == sensor


async def test_create_validation(db_client: AsyncClient) -> None:
    asset = await _asset(db_client)
    base = {
        "asset_id": asset["id"],
        "tag": "T",
        "name": "t",
        "sensor_type": "temperature",
        "unit": "degC",
        "sampling_rate_hz": 1,
    }
    for extra in (
        {"warn_high": 90, "alarm_high": 80},
        {"warn_low": 50, "warn_high": 50},
        {"sampling_rate_hz": 0},
        {"sensor_type": "smell"},
        {"asset_id": str(uuid.uuid4())},
    ):
        assert (await db_client.post(URL, json={**base, **extra})).status_code == 422, extra


async def test_tag_unique_per_asset(db_client: AsyncClient) -> None:
    asset = await _asset(db_client)
    await make_sensor(db_client, asset["id"], tag="VIB-DE")
    body = {
        "asset_id": asset["id"],
        "tag": "vib-de",
        "name": "dup",
        "sensor_type": "vibration",
        "unit": "mm/s",
        "sampling_rate_hz": 10,
    }
    assert (await db_client.post(URL, json=body)).status_code == 409


async def test_patch_validates_thresholds_against_stored_values(db_client: AsyncClient) -> None:
    asset = await _asset(db_client)
    sensor = await make_sensor(db_client, asset["id"], warn_high=4.5, alarm_high=7.1)
    url = f"{URL}/{sensor['id']}"

    # warn_high alone is valid in isolation, but exceeds the stored alarm_high.
    resp = await db_client.patch(url, json={"warn_high": 8.0})
    assert resp.status_code == 422
    assert "warn_high must be <= alarm_high" in resp.json()["detail"]

    # Raising both together is fine.
    resp = await db_client.patch(url, json={"warn_high": 8.0, "alarm_high": 11.0})
    assert resp.status_code == 200
    assert (resp.json()["warn_high"], resp.json()["alarm_high"]) == (8.0, 11.0)

    # Clearing a threshold is allowed; clearing a required field is not.
    assert (await db_client.patch(url, json={"alarm_high": None})).json()["alarm_high"] is None
    assert (await db_client.patch(url, json={"unit": None})).status_code == 422


async def test_filters(db_client: AsyncClient) -> None:
    asset = await _asset(db_client)
    await make_sensor(db_client, asset["id"], tag="VIB-DE")
    await make_sensor(
        db_client, asset["id"], tag="TMP-1", sensor_type="temperature", unit="degC", is_active=False
    )

    async def tags(**params: str) -> list[str]:
        return [s["tag"] for s in (await db_client.get(URL, params=params)).json()["items"]]

    assert await tags(asset_id=asset["id"]) == ["TMP-1", "VIB-DE"]
    assert await tags(sensor_type="vibration") == ["VIB-DE"]
    assert await tags(is_active="false") == ["TMP-1"]


async def test_delete_blocked_once_readings_exist(db_client: AsyncClient) -> None:
    asset = await _asset(db_client)
    sensor = await make_sensor(db_client, asset["id"])
    await _insert_readings(sensor["id"], [(datetime.now(UTC), 1.0)])

    resp = await db_client.delete(f"{URL}/{sensor['id']}")
    assert resp.status_code == 409
    assert "deactivate" in resp.json()["detail"]


async def test_readings_window_order_and_truncation(db_client: AsyncClient) -> None:
    asset = await _asset(db_client)
    sensor = await make_sensor(db_client, asset["id"])
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    # Inserted out of order on purpose; one point falls outside the window.
    await _insert_readings(
        sensor["id"],
        [(t0 + timedelta(seconds=s), float(s)) for s in (30, 10, 20, 0)]
        + [(t0 + timedelta(hours=2), 99.0)],
    )
    url = f"{URL}/{sensor['id']}/readings"
    window = {"start": t0.isoformat(), "end": (t0 + timedelta(hours=1)).isoformat()}

    body = (await db_client.get(url, params=window)).json()
    assert body["unit"] == "mm/s"
    assert [r["value"] for r in body["readings"]] == [0.0, 10.0, 20.0, 30.0]
    assert (body["count"], body["truncated"]) == (4, False)

    body = (await db_client.get(url, params={**window, "limit": 3})).json()
    assert [r["value"] for r in body["readings"]] == [0.0, 10.0, 20.0]
    assert (body["count"], body["truncated"]) == (3, True)

    # end is exclusive
    body = (
        await db_client.get(
            url, params={"start": t0.isoformat(), "end": (t0 + timedelta(seconds=30)).isoformat()}
        )
    ).json()
    assert [r["value"] for r in body["readings"]] == [0.0, 10.0, 20.0]

    # Naive timestamps are interpreted as UTC.
    naive = {"start": "2026-01-01T00:00:00", "end": "2026-01-01T00:00:15"}
    assert [r["value"] for r in (await db_client.get(url, params=naive)).json()["readings"]] == [
        0.0,
        10.0,
    ]


async def test_readings_rejects_bad_windows(db_client: AsyncClient) -> None:
    asset = await _asset(db_client)
    sensor = await make_sensor(db_client, asset["id"])
    url = f"{URL}/{sensor['id']}/readings"
    t0 = datetime(2026, 1, 1, tzinfo=UTC)

    backwards = {"start": t0.isoformat(), "end": (t0 - timedelta(seconds=1)).isoformat()}
    too_long = {"start": t0.isoformat(), "end": (t0 + timedelta(days=8)).isoformat()}
    assert (await db_client.get(url, params=backwards)).status_code == 422
    assert (await db_client.get(url, params=too_long)).status_code == 422
    assert (await db_client.get(f"{URL}/{uuid.uuid4()}/readings")).status_code == 404


async def test_database_enforces_threshold_order(db_client: AsyncClient) -> None:
    """Check constraints back up API validation for writers that bypass it."""
    asset = await _asset(db_client)
    sensor = await make_sensor(db_client, asset["id"])
    with pytest.raises(IntegrityError, match="ck_sensors_high_order"):
        async with get_engine().begin() as conn:
            await conn.execute(
                text("UPDATE sensors SET warn_high = 9, alarm_high = 5 WHERE id = :id"),
                {"id": uuid.UUID(sensor["id"])},
            )


async def test_readings_is_hypertable_when_timescaledb_present(db_client: AsyncClient) -> None:
    async with get_engine().connect() as conn:
        has_ts = await conn.scalar(text("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'"))
        if not has_ts:
            pytest.skip("TimescaleDB not installed in this database")
        hypertables = await conn.scalar(
            text(
                "SELECT count(*) FROM timescaledb_information.hypertables "
                "WHERE hypertable_name = 'sensor_readings' AND compression_enabled"
            )
        )
    assert hypertables == 1
