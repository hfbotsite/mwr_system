"""ai_pipeline_settings: require_topic_match (D-087a)

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-20
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0037"
down_revision: Union[str, None] = "0036"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "ai_pipeline_settings",
        sa.Column(
            "require_topic_match",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )


def downgrade() -> None:
    op.drop_column("ai_pipeline_settings", "require_topic_match")
