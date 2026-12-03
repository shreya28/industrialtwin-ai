"""Analytics (milestone 9): 15-minute telemetry rollups, the rollup watermark, operational
recommendations, and a BRIN index on ``machine_readings.received_at``.

New tables only; no existing data changes. ``machine_rollups`` starts empty and the API's
analytics job fills it from ``machine_readings`` (every existing reading is rolled up on its
first run).

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_machine_readings_received_at",
        "machine_readings",
        ["received_at"],
        unique=False,
        postgresql_using="brin",
    )
    op.create_table(
        "analytics_jobs",
        sa.Column("name", sa.String(length=48), nullable=False),
        sa.Column("watermark", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "details", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_analytics_jobs")),
    )
    op.create_table(
        "machine_rollups",
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("bucket", sa.DateTime(timezone=True), nullable=False),
        sa.Column("samples", sa.Integer(), nullable=False),
        sa.Column("minutes_reporting", sa.Integer(), nullable=False),
        sa.Column("minutes_running", sa.Integer(), nullable=False),
        sa.Column("power_sum_kw", sa.Float(), nullable=False),
        sa.Column("power_minutes", sa.Integer(), nullable=False),
        sa.Column("power_peak_kw", sa.Float(), nullable=True),
        sa.Column("utilization_sum", sa.Float(), nullable=False),
        sa.Column("utilization_minutes", sa.Integer(), nullable=False),
        sa.Column("temperature_sum", sa.Float(), nullable=False),
        sa.Column("temperature_minutes", sa.Integer(), nullable=False),
        sa.Column("vibration_sum", sa.Float(), nullable=False),
        sa.Column("vibration_minutes", sa.Integer(), nullable=False),
        sa.Column("minutes_normal", sa.Integer(), nullable=False),
        sa.Column("minutes_degraded", sa.Integer(), nullable=False),
        sa.Column("minutes_warning", sa.Integer(), nullable=False),
        sa.Column("minutes_critical", sa.Integer(), nullable=False),
        sa.Column("health_sum", sa.Float(), nullable=False),
        sa.Column("health_minutes", sa.Integer(), nullable=False),
        sa.Column("simulated_minutes", sa.Integer(), nullable=False),
        sa.Column(
            "computed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name=op.f("fk_machine_rollups_asset_id_assets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("asset_id", "bucket", name=op.f("pk_machine_rollups")),
    )
    op.create_index("ix_machine_rollups_bucket", "machine_rollups", ["bucket"], unique=False)
    op.create_table(
        "analytics_recommendations",
        sa.Column("number", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("dedup_key", sa.String(length=160), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("impact", sa.String(length=16), nullable=False),
        sa.Column("impact_detail", sa.Text(), nullable=False),
        sa.Column("confidence", sa.String(length=16), nullable=False),
        sa.Column("priority", sa.Float(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("simulated", sa.Boolean(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "new",
                "accepted",
                "rejected",
                "completed",
                name="recommendation_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("status_note", sa.Text(), nullable=True),
        sa.Column("decided_by_id", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("incident_id", sa.Uuid(), nullable=True),
        sa.Column("work_order_id", sa.Uuid(), nullable=True),
        sa.Column("alert_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("anomaly_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("first_detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name=op.f("fk_analytics_recommendations_asset_id_assets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by_id"],
            ["users.id"],
            name=op.f("fk_analytics_recommendations_decided_by_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["incidents.id"],
            name=op.f("fk_analytics_recommendations_incident_id_incidents"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["work_order_id"],
            ["work_orders.id"],
            name=op.f("fk_analytics_recommendations_work_order_id_work_orders"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analytics_recommendations")),
        sa.UniqueConstraint("number", name=op.f("uq_analytics_recommendations_number")),
    )
    op.create_index(
        "ix_analytics_recommendations_asset_id",
        "analytics_recommendations",
        ["asset_id"],
        unique=False,
    )
    op.create_index(
        "ix_analytics_recommendations_status_priority",
        "analytics_recommendations",
        ["status", "priority"],
        unique=False,
    )
    op.create_index(
        "uq_analytics_recommendations_open",
        "analytics_recommendations",
        ["asset_id", "dedup_key"],
        unique=True,
        postgresql_where=sa.text("status IN ('new', 'accepted')"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_analytics_recommendations_open",
        table_name="analytics_recommendations",
        postgresql_where=sa.text("status IN ('new', 'accepted')"),
    )
    op.drop_index(
        "ix_analytics_recommendations_status_priority", table_name="analytics_recommendations"
    )
    op.drop_index("ix_analytics_recommendations_asset_id", table_name="analytics_recommendations")
    op.drop_table("analytics_recommendations")
    op.drop_index("ix_machine_rollups_bucket", table_name="machine_rollups")
    op.drop_table("machine_rollups")
    op.drop_table("analytics_jobs")
    op.drop_index("ix_machine_readings_received_at", table_name="machine_readings")
