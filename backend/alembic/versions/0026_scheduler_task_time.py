"""scheduler_tasks: task_time (D-065)

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0026"
down_revision: Union[str, None] = "0025"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("scheduler_tasks") as batch:
        batch.add_column(sa.Column("task_time", sa.Time(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("scheduler_tasks") as batch:
        batch.drop_column("task_time")
