"""scheduler_tasks: assignees (D-034, owner request 02.12.2026)

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-02
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0019"
down_revision: Union[str, None] = "0018"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    # batch mode: SQLite does not support ALTER of constraints (the
    # migration smoke test runs on SQLite); PostgreSQL works too.
    with op.batch_alter_table("scheduler_tasks") as batch:
        batch.add_column(sa.Column("assignee_user_id", _FK, nullable=True))
        batch.add_column(
            sa.Column("assignee_role_code", sa.String(length=32), nullable=True)
        )
        batch.create_index("ix_scheduler_tasks_assignee", ["assignee_user_id"])
        batch.create_foreign_key(
            "fk_scheduler_tasks_assignee",
            "users",
            ["assignee_user_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("scheduler_tasks") as batch:
        batch.drop_constraint("fk_scheduler_tasks_assignee", type_="foreignkey")
        batch.drop_index("ix_scheduler_tasks_assignee")
        batch.drop_column("assignee_role_code")
        batch.drop_column("assignee_user_id")
