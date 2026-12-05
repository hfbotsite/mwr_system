"""scheduler_tasks: organizer tasks for the post scheduler (D-033, owner
request 02.12.2026)

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-02
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0018"
down_revision: Union[str, None] = "0017"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
_FK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
_TS = sa.DateTime(timezone=True)
_NOW = sa.func.now()


def upgrade() -> None:
    op.create_table(
        "scheduler_tasks",
        sa.Column("id", _ID, primary_key=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("task_date", sa.Date(), nullable=False),
        sa.Column("channel_id", _FK, nullable=True),
        sa.Column("is_done", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_by", _FK, nullable=True),
        sa.Column("created_at", _TS, nullable=False, server_default=_NOW),
        sa.Column("updated_at", _TS, nullable=False, server_default=_NOW),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["publishing_channels.id"],
            ondelete="SET NULL",
            name="fk_scheduler_tasks_channel",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_scheduler_tasks_creator",
        ),
    )
    op.create_index("ix_scheduler_tasks_date", "scheduler_tasks", ["task_date"])


def downgrade() -> None:
    op.drop_index("ix_scheduler_tasks_date", table_name="scheduler_tasks")
    op.drop_table("scheduler_tasks")
