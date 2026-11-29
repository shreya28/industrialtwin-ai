"""Sites, assets, sensors and sensor readings.

When the TimescaleDB extension is available (docker compose / production), the
``sensor_readings`` table becomes a hypertable with native compression for chunks
older than 7 days. On plain PostgreSQL (e.g. a local Postgres.app) it stays a
regular table with the same schema, so the API behaves identically.

Revision ID: 0001
Revises:
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ASSET_TYPES = ("pump", "motor", "compressor", "fan", "gearbox")
ASSET_STATUSES = ("operational", "maintenance", "offline", "decommissioned")
SENSOR_TYPES = ("vibration", "temperature", "current", "pressure", "flow", "speed")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _timestamps() -> list[sa.Column[sa.DateTime]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def _uuid_pk() -> sa.Column[sa.Uuid]:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _timescale_available() -> bool:
    if op.get_context().as_sql:  # offline SQL generation: emit the portable schema only
        return False
    found = op.get_bind().execute(
        sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb'")
    )
    return found.scalar() is not None


def upgrade() -> None:
    op.create_table(
        "sites",
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("location", sa.String(300), nullable=True),
        sa.Column("timezone", sa.String(64), server_default="UTC", nullable=False),
        _uuid_pk(),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_sites"),
        sa.UniqueConstraint("code", name="uq_sites_code"),
    )

    op.create_table(
        "assets",
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("tag", sa.String(32), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("asset_type", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), server_default="operational", nullable=False),
        sa.Column("manufacturer", sa.String(120), nullable=True),
        sa.Column("model", sa.String(120), nullable=True),
        sa.Column("serial_number", sa.String(120), nullable=True),
        sa.Column("rated_power_kw", sa.Float(), nullable=True),
        sa.Column("rated_speed_rpm", sa.Float(), nullable=True),
        sa.Column("commissioned_on", sa.Date(), nullable=True),
        _uuid_pk(),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_assets"),
        sa.ForeignKeyConstraint(
            ["site_id"], ["sites.id"], name="fk_assets_site_id_sites", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("site_id", "tag", name="uq_assets_site_id_tag"),
        sa.CheckConstraint(_in("asset_type", ASSET_TYPES), name="ck_assets_asset_type"),
        sa.CheckConstraint(_in("status", ASSET_STATUSES), name="ck_assets_asset_status"),
        sa.CheckConstraint(
            "rated_power_kw IS NULL OR rated_power_kw > 0", name="ck_assets_rated_power_positive"
        ),
        sa.CheckConstraint(
            "rated_speed_rpm IS NULL OR rated_speed_rpm > 0", name="ck_assets_rated_speed_positive"
        ),
    )

    op.create_table(
        "sensors",
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("tag", sa.String(32), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("sensor_type", sa.String(32), nullable=False),
        sa.Column("unit", sa.String(16), nullable=False),
        sa.Column("sampling_rate_hz", sa.Float(), nullable=False),
        sa.Column("mount_point", sa.String(120), nullable=True),
        sa.Column("warn_low", sa.Float(), nullable=True),
        sa.Column("alarm_low", sa.Float(), nullable=True),
        sa.Column("warn_high", sa.Float(), nullable=True),
        sa.Column("alarm_high", sa.Float(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        _uuid_pk(),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_sensors"),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["assets.id"], name="fk_sensors_asset_id_assets", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("asset_id", "tag", name="uq_sensors_asset_id_tag"),
        sa.CheckConstraint(_in("sensor_type", SENSOR_TYPES), name="ck_sensors_sensor_type"),
        sa.CheckConstraint("sampling_rate_hz > 0", name="ck_sensors_sampling_rate_positive"),
        sa.CheckConstraint(
            "alarm_low IS NULL OR warn_low IS NULL OR alarm_low <= warn_low",
            name="ck_sensors_low_order",
        ),
        sa.CheckConstraint(
            "warn_high IS NULL OR alarm_high IS NULL OR warn_high <= alarm_high",
            name="ck_sensors_high_order",
        ),
        sa.CheckConstraint(
            "warn_low IS NULL OR warn_high IS NULL OR warn_low < warn_high",
            name="ck_sensors_warn_order",
        ),
    )

    op.create_table(
        "sensor_readings",
        sa.Column("sensor_id", sa.Uuid(), nullable=False),
        sa.Column("time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("sensor_id", "time", name="pk_sensor_readings"),
        sa.ForeignKeyConstraint(
            ["sensor_id"],
            ["sensors.id"],
            name="fk_sensor_readings_sensor_id_sensors",
            ondelete="RESTRICT",
        ),
    )

    if _timescale_available():
        op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
        # No default (time DESC) index: every query filters by sensor, which the
        # (sensor_id, time) primary key already serves. It would also be schema drift
        # that `alembic check` reports, since the models don't declare it.
        op.execute(
            "SELECT create_hypertable('sensor_readings', by_range('time', INTERVAL '1 day'), "
            "create_default_indexes => false)"
        )
        op.execute(
            "ALTER TABLE sensor_readings SET ("
            "timescaledb.compress, "
            "timescaledb.compress_segmentby = 'sensor_id', "
            "timescaledb.compress_orderby = 'time DESC')"
        )
        op.execute("SELECT add_compression_policy('sensor_readings', INTERVAL '7 days')")


def downgrade() -> None:
    # Dropping a hypertable also removes its chunks and policies.
    op.drop_table("sensor_readings")
    op.drop_table("sensors")
    op.drop_table("assets")
    op.drop_table("sites")
