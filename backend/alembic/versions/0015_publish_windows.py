"""publishing_channels: daily delivery windows (MVP-016, CONTENT_SCHEDULER.md)

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-29

Publication windows per channel (ТЗ §4.11 Auto Publishing по расписанию):

* publish_from / publish_to — TIME (nullable). NULL/NULL = round-the-clock
  delivery (back-compat). Both must be set together; the bot delivery loop
  delivers `approved` publications only inside the channel's window
  (UTC; outside the window rows stay approved and wait).

Portable: sa.Time() works on PostgreSQL and SQLite (stored as TEXT).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0015"
down_revision: Union[str, None] = "0014"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "publishing_channels",
        sa.Column("publish_from", sa.Time(), nullable=True),
    )
    op.add_column(
        "publishing_channels",
        sa.Column("publish_to", sa.Time(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("publishing_channels", "publish_to")
    op.drop_column("publishing_channels", "publish_from")
