"""content_translations: tokens_used (MVP-017, owner review)

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0017"
down_revision: Union[str, None] = "0016"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "content_translations",
        sa.Column("tokens_used", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("content_translations", "tokens_used")
