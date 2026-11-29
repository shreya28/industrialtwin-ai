"""Anomaly episodes and drift events (milestone 5).

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "machine_anomalies",
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("category", sa.String(32), nullable=False),
        sa.Column("alert", sa.Boolean(), nullable=False),
        sa.Column("assessments", sa.Integer(), nullable=False),
        sa.Column("model_version", sa.String(32), nullable=False),
        sa.Column("scores", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("contributions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("residuals", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("guard", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("novelty", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name="fk_machine_anomalies_asset_id_assets",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_machine_anomalies"),
    )
    op.create_index(
        "ix_machine_anomalies_asset_id_started_at",
        "machine_anomalies",
        ["asset_id", "started_at"],
    )
    op.create_index("ix_machine_anomalies_started_at", "machine_anomalies", ["started_at"])

    op.create_table(
        "drift_events",
        sa.Column(
            "detected_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("method", sa.String(16), nullable=False),
        sa.Column("feature", sa.String(64), nullable=True),
        sa.Column("statistic", sa.Float(), nullable=False),
        sa.Column("p_value", sa.Float(), nullable=True),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("recommendation", sa.String(200), nullable=True),
        sa.Column("model_version", sa.String(32), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["assets.id"], name="fk_drift_events_asset_id_assets", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_drift_events"),
    )
    op.create_index("ix_drift_events_detected_at", "drift_events", ["detected_at"])
    op.create_index(
        "ix_drift_events_asset_id_detected_at", "drift_events", ["asset_id", "detected_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_drift_events_asset_id_detected_at", table_name="drift_events")
    op.drop_index("ix_drift_events_detected_at", table_name="drift_events")
    op.drop_table("drift_events")
    op.drop_index("ix_machine_anomalies_started_at", table_name="machine_anomalies")
    op.drop_index("ix_machine_anomalies_asset_id_started_at", table_name="machine_anomalies")
    op.drop_table("machine_anomalies")
