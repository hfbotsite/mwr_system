"""content_publications: approved-text snapshot hash (D-048)

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0022"
down_revision: Union[str, None] = "0021"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("content_publications") as batch:
        batch.add_column(
            sa.Column("approved_text_hash", sa.String(length=64), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("content_publications") as batch:
        batch.drop_column("approved_text_hash")
