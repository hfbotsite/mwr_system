"""ai_runs: full run log column (D-090)

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-20
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0038"
down_revision: Union[str, None] = "0037"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("ai_runs", sa.Column("log", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("ai_runs", "log")
