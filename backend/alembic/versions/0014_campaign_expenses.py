"""campaign_expenses: campaign expense facts (D-013 interim)

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-24

MVP-010 (CAMPAIGN_ANALYTICS.md / ТЗ §4.3 «учёт расходов», §4.14 Marketing
KPI cost metrics):

* campaign_expenses — append-only expense facts attached to share links
  (the attribution grain, D-015). Original currency + amount stored as-is
  (D-013 interim: aggregation groups by currency WITHOUT conversion — the
  single reporting currency decision stays with the owner).

Portable types: Numeric(12,2) for amounts (works on sqlite and PG).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0014"
down_revision: Union[str, None] = "0013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

AMOUNT = sa.Numeric(12, 2)
TS = sa.DateTime(timezone=True)
NOW = sa.text("CURRENT_TIMESTAMP")


def upgrade() -> None:
    op.create_table(
        "campaign_expenses",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("share_link_id", sa.BigInteger(), nullable=False),
        sa.Column("amount", AMOUNT, nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("expense_date", sa.Date(), nullable=False),
        sa.Column("note", sa.String(length=255), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.Column("updated_at", TS, nullable=False, server_default=NOW),
        sa.ForeignKeyConstraint(
            ["share_link_id"], ["share_links.id"], name="fk_campaign_exp_link",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name="fk_campaign_exp_creator",
            ondelete="SET NULL",
        ),
    )
    op.create_index(
        "ix_campaign_exp_link", "campaign_expenses", ["share_link_id"]
    )
    op.create_index(
        "ix_campaign_exp_date", "campaign_expenses", ["expense_date"]
    )


def downgrade() -> None:
    op.drop_index("ix_campaign_exp_date", table_name="campaign_expenses")
    op.drop_index("ix_campaign_exp_link", table_name="campaign_expenses")
    op.drop_table("campaign_expenses")
