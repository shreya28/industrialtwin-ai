"""Machine telemetry: wide readings hypertable, current machine states, new sensor types.

* ``sensors.sensor_type`` gains ``power`` and ``utilization`` so every telemetry metric can
  carry operating limits.
* ``machine_readings``: one row per machine per telemetry frame. A TimescaleDB hypertable
  (1-day chunks, compressed after 7 days, segmented by machine) when the extension is
  available; a plain table otherwise.
* ``machine_states``: latest evaluated state per machine.

Downgrade drops both tables (and their data) and fails if sensors of the new types exist.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_SENSOR_TYPES = ("vibration", "temperature", "current", "pressure", "flow", "speed")
NEW_SENSOR_TYPES = (*OLD_SENSOR_TYPES, "power", "utilization")
MACHINE_STATES = ("normal", "degraded", "warning", "critical", "offline")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _timescale_available() -> bool:
    if op.get_context().as_sql:
        return False
    found = op.get_bind().execute(
        sa.text("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")
    )
    return found.scalar() is not None


def upgrade() -> None:
    op.drop_constraint("ck_sensors_sensor_type", "sensors", type_="check")
    op.create_check_constraint(
        "ck_sensors_sensor_type", "sensors", _in("sensor_type", NEW_SENSOR_TYPES)
    )

    op.create_table(
        "machine_readings",
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=True),
        sa.Column("temperature_c", sa.Float(), nullable=True),
        sa.Column("vibration_mm_s", sa.Float(), nullable=True),
        sa.Column("pressure_bar", sa.Float(), nullable=True),
        sa.Column("current_a", sa.Float(), nullable=True),
        sa.Column("power_kw", sa.Float(), nullable=True),
        sa.Column("rpm", sa.Float(), nullable=True),
        sa.Column("utilization_pct", sa.Float(), nullable=True),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("sim_scenario", sa.String(32), nullable=True),
        sa.Column("sim_health", sa.Float(), nullable=True),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("asset_id", "time", name="pk_machine_readings"),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name="fk_machine_readings_asset_id_assets",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(_in("state", MACHINE_STATES), name="ck_machine_readings_machine_state"),
    )

    op.create_table(
        "machine_states",
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("reasons", postgresql.JSONB(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("state_since", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_reading_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("asset_id", name="pk_machine_states"),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name="fk_machine_states_asset_id_assets",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(_in("state", MACHINE_STATES), name="ck_machine_states_machine_state"),
    )

    # Migration 0001 created the extension if it was available.
    if _timescale_available():
        op.execute(
            "SELECT create_hypertable('machine_readings', by_range('time', INTERVAL '1 day'), "
            "create_default_indexes => false)"
        )
        op.execute(
            "ALTER TABLE machine_readings SET ("
            "timescaledb.compress, "
            "timescaledb.compress_segmentby = 'asset_id', "
            "timescaledb.compress_orderby = 'time DESC')"
        )
        op.execute("SELECT add_compression_policy('machine_readings', INTERVAL '7 days')")


def downgrade() -> None:
    op.drop_table("machine_states")
    op.drop_table("machine_readings")
    op.drop_constraint("ck_sensors_sensor_type", "sensors", type_="check")
    op.create_check_constraint(
        "ck_sensors_sensor_type", "sensors", _in("sensor_type", OLD_SENSOR_TYPES)
    )
