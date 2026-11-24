"""consent_types + consents: consent reference and append-only consent
history

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-24

MVP-006 (PRIVACY_AND_CONSENT.md, ТЗ §4.15 / acceptance scenario ТЗ §7.2-16):

* new ``consent_types`` reference — the consent vocabulary (seed of two
  types: marketing_messages, data_processing), insert-if-missing;
* new ``consents`` — append-only consent facts (grant OR revocation);
  the current state is the latest row per (user, type) by
  (created_at, id). No UNIQUE constraint: the history IS the point.

No RBAC changes: the permission matrix stays at v4 (16 permissions /
47 grants). Staff reading rides the existing ``funnel:read`` +
``ensure_user_access``; user writes are principal-based self-service
(``/me/consents``) without new permissions.

Portable types only: Integer-with-variant PKs, CURRENT_TIMESTAMP defaults,
no PostgreSQL-specific constructs.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.models.seed import seed_consent_types_sync

# revision identifiers, used by Alembic.
revision: str = "0010"
down_revision: Union[str, None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "consent_types",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name_en", sa.String(length=120), nullable=True),
        sa.Column("name_ru", sa.String(length=120), nullable=True),
        sa.UniqueConstraint("code", name="uq_consent_types_code"),
    )

    op.create_table(
        "consents",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("consent_type_code", sa.String(length=32), nullable=False),
        sa.Column("granted", sa.Boolean(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_consents_user", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["consent_type_code"],
            ["consent_types.code"],
            name="fk_consents_type",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_consents_user_type", "consents", ["user_id", "consent_type_code"])

    # Seed the two consent types (single source of truth in app.models.seed).
    seed_consent_types_sync(op.get_bind())


def downgrade() -> None:
    op.drop_index("ix_consents_user_type", table_name="consents")
    op.drop_table("consents")
    op.drop_table("consent_types")
