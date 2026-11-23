"""touch_index: index on touch_events.telegram_user_id

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-23

MVP-004a (review fix): touch events are looked up by visitor
(``telegram_user_id`` — touch history for a Telegram user), which until
now required a full scan on PostgreSQL. Portable construct, no data
changes.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_touch_events_telegram_user", "touch_events", ["telegram_user_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_touch_events_telegram_user", table_name="touch_events")
