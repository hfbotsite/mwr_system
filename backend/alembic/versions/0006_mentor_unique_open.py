"""mentor unique open assignment per user

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-23

MVP-003a (code review P2 + security review P2): partial unique index
guaranteeing at most ONE open (``ended_at IS NULL``) mentor assignment per
user at the database level. The assign endpoint closes previous open rows
before inserting, but two concurrent assigns could both observe "no open
row" and insert — the index turns that race into an IntegrityError, which
the endpoint translates into 409.

Portable: partial indexes with a WHERE clause are supported by both
PostgreSQL (``postgresql_where``) and SQLite (``sqlite_where``).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX_NAME = "uq_mentor_open_per_user"


def upgrade() -> None:
    op.create_index(
        INDEX_NAME,
        "mentor_assignments",
        ["user_id"],
        unique=True,
        sqlite_where=sa.text("ended_at IS NULL"),
        postgresql_where=sa.text("ended_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="mentor_assignments")
