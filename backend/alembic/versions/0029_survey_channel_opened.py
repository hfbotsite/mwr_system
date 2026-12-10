"""bot_surveys: channel_opened_at (D-068)

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0029"
down_revision: Union[str, None] = "0028"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("bot_surveys") as batch:
        batch.add_column(sa.Column("channel_opened_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("bot_surveys") as batch:
        batch.drop_column("channel_opened_at")
