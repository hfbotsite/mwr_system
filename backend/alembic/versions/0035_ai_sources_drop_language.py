"""ai_sources: drop the owner-facing language choice (D-081)

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-20

The pipeline detects the source material language itself; the source
language column was never used by the run logic.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0035"
down_revision: Union[str, None] = "0034"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column("ai_sources", "language")


def downgrade() -> None:
    op.add_column(
        "ai_sources",
        sa.Column("language", sa.String(8), nullable=True),
    )
