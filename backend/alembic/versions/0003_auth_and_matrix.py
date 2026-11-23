"""auth: sessions table, FK indexes, RU role names, matrix reconcile

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-23

MVP-001b (ACCESS_CONTROL.md):

* new ``sessions`` table for human bearer-token authentication
  (only sha256 token hashes are stored);
* explicit indexes on FK columns used for lookups (portable types only);
* RU display names fixed for three role codes;
* role_permissions fully reconciled to the declared seed matrix (closes any
  drift from manual grants).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.models.seed import seed_identity_sync

# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# code -> (old name_ru, new name_ru); used by upgrade / downgrade.
RU_NAME_CHANGES: dict[str, tuple[str, str]] = {
    "team_manager": ("Team Manager", "Руководитель команды"),
    "sales_manager": ("Sales Manager", "Руководитель продаж"),
    "content_manager": ("Content Manager", "Контент-менеджер"),
}


def _set_role_names(bind, mapping: dict[str, str]) -> None:
    for code, name_ru in mapping.items():
        bind.execute(
            sa.text("UPDATE roles SET name_ru = :name_ru WHERE code = :code"),
            {"name_ru": name_ru, "code": code},
        )


def upgrade() -> None:
    bind = op.get_bind()

    op.create_table(
        "sessions",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_sessions_user", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("token_hash", name="uq_sessions_token_hash"),
    )
    op.create_index("ix_sessions_user", "sessions", ["user_id"])

    op.create_index("ix_tg_accounts_user", "telegram_accounts", ["user_id"])
    op.create_index("ix_user_roles_role", "user_roles", ["role_id"])
    op.create_index("ix_user_interests_interest", "user_interests", ["interest_id"])
    op.create_index(
        "ix_role_permissions_permission", "role_permissions", ["permission_id"]
    )

    _set_role_names(bind, {code: new for code, (_, new) in RU_NAME_CHANGES.items()})

    # Reconcile role_permissions against the declared matrix. Since MVP-002
    # the declared matrix (v2) includes the CRM permissions; 0004 seeds the
    # funnel stage reference (needs its table, created there).
    seed_identity_sync(bind)


def downgrade() -> None:
    bind = op.get_bind()

    op.drop_index("ix_role_permissions_permission", table_name="role_permissions")
    op.drop_index("ix_user_interests_interest", table_name="user_interests")
    op.drop_index("ix_user_roles_role", table_name="user_roles")
    op.drop_index("ix_tg_accounts_user", table_name="telegram_accounts")
    op.drop_index("ix_sessions_user", table_name="sessions")
    op.drop_table("sessions")

    _set_role_names(bind, {code: old for code, (old, _) in RU_NAME_CHANGES.items()})
