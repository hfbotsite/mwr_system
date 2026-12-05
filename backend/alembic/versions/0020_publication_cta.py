"""content_publications: CTA deep links (D-035 Этап C, owner request
03.12.2026)

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-03
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0020"
down_revision: Union[str, None] = "0019"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    # batch mode: SQLite is part of the migration smoke test and does not
    # support ALTER of constraints.
    with op.batch_alter_table("content_publications") as batch:
        batch.add_column(
            sa.Column("cta_text", sa.String(length=120), nullable=True)
        )
        batch.add_column(sa.Column("cta_share_link_id", _FK, nullable=True))
        batch.create_index(
            "ix_content_publications_cta_link", ["cta_share_link_id"]
        )
        batch.create_foreign_key(
            "fk_content_publications_cta_link",
            "share_links",
            ["cta_share_link_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("content_publications") as batch:
        batch.drop_constraint(
            "fk_content_publications_cta_link", type_="foreignkey"
        )
        batch.drop_index("ix_content_publications_cta_link")
        batch.drop_column("cta_share_link_id")
        batch.drop_column("cta_text")
