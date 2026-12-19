"""ai_pipeline settings: per-block tuning columns (D-079a)

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-19
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0034"
down_revision: Union[str, None] = "0033"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "ai_pipeline_settings",
        sa.Column("topic_lookback_days", sa.Integer(), nullable=False, server_default="30"),
    )
    op.add_column(
        "ai_pipeline_settings",
        sa.Column("source_min_text_len", sa.Integer(), nullable=False, server_default="40"),
    )
    op.add_column(
        "ai_pipeline_settings",
        sa.Column("prompt_template", sa.Text(), nullable=True),
    )
    op.add_column(
        "ai_pipeline_settings",
        sa.Column("media_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "ai_pipeline_settings",
        sa.Column("media_max_photos", sa.Integer(), nullable=False, server_default="10"),
    )
    op.add_column(
        "ai_pipeline_settings",
        sa.Column("cta_text", sa.String(500), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("ai_pipeline_settings", "cta_text")
    op.drop_column("ai_pipeline_settings", "media_max_photos")
    op.drop_column("ai_pipeline_settings", "media_enabled")
    op.drop_column("ai_pipeline_settings", "prompt_template")
    op.drop_column("ai_pipeline_settings", "source_min_text_len")
    op.drop_column("ai_pipeline_settings", "topic_lookback_days")
