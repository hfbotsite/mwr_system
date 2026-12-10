"""bot_surveys: channel_subscribed_at (D-069)

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0030"
down_revision: Union[str, None] = "0029"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("bot_surveys") as batch:
        batch.add_column(sa.Column("channel_subscribed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("bot_surveys") as batch:
        batch.drop_column("channel_subscribed_at")
