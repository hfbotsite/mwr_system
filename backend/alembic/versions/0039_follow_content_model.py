"""ai_pipeline_settings: follow_content_model toggle (D-093)

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-21
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0039"
down_revision: Union[str, None] = "0038"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "ai_pipeline_settings",
        sa.Column(
            "follow_content_model",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )


def downgrade() -> None:
    op.drop_column("ai_pipeline_settings", "follow_content_model")
