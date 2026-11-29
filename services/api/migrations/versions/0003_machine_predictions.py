"""Machine predictions: model outputs per machine over time.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "machine_predictions",
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("model_version", sa.String(32), nullable=False),
        sa.Column("degradation", sa.Float(), nullable=False),
        sa.Column("failure_risk", sa.Float(), nullable=False),
        sa.Column("failure_risk_level", sa.String(16), nullable=False),
        sa.Column("rul_hours", sa.Float(), nullable=True),
        sa.Column("confidence", sa.String(16), nullable=False),
        sa.Column("data_completeness", sa.Float(), nullable=False),
        sa.Column("temperature_forecast", postgresql.JSONB(), nullable=False),
        sa.Column("vibration_forecast", postgresql.JSONB(), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_machine_predictions"),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name="fk_machine_predictions_asset_id_assets",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_machine_predictions_asset_id_created_at",
        "machine_predictions",
        ["asset_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_machine_predictions_asset_id_created_at", "machine_predictions")
    op.drop_table("machine_predictions")
