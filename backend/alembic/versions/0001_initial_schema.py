"""identity schema: users, telegram_accounts, roles, permissions,
role_permissions, user_roles, interests, user_interests

Revision ID: 0001
Revises:
Create Date: 2026-11-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column(
            "id", sa.Integer().with_variant(sa.BigInteger(), "postgresql"), primary_key=True
        ),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("password_hash", sa.String(length=255), nullable=True),
        sa.Column("display_name", sa.String(length=255), nullable=True),
        sa.Column("locale", sa.String(length=8), nullable=False, server_default="ru"),
        sa.Column("country_code", sa.String(length=2), nullable=True),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="active"
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )

    op.create_table(
        "telegram_accounts",
        sa.Column(
            "id", sa.Integer().with_variant(sa.BigInteger(), "postgresql"), primary_key=True
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column("first_name", sa.String(length=255), nullable=True),
        sa.Column("last_name", sa.String(length=255), nullable=True),
        sa.Column("language_code", sa.String(length=8), nullable=True),
        sa.Column(
            "is_primary", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column("authenticated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_tg_accounts_user", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("telegram_user_id", name="uq_tg_accounts_tg_user_id"),
    )

    op.create_table(
        "roles",
        sa.Column(
            "id", sa.Integer().with_variant(sa.BigInteger(), "postgresql"), primary_key=True
        ),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name_en", sa.String(length=64), nullable=True),
        sa.Column("name_ru", sa.String(length=64), nullable=True),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("code", name="uq_roles_code"),
    )

    op.create_table(
        "permissions",
        sa.Column(
            "id", sa.Integer().with_variant(sa.BigInteger(), "postgresql"), primary_key=True
        ),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.UniqueConstraint("code", name="uq_permissions_code"),
    )

    op.create_table(
        "role_permissions",
        sa.Column("role_id", sa.BigInteger(), primary_key=True),
        sa.Column("permission_id", sa.BigInteger(), primary_key=True),
        sa.ForeignKeyConstraint(
            ["role_id"], ["roles.id"], name="fk_role_perm_role", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["permission_id"],
            ["permissions.id"],
            name="fk_role_perm_permission",
            ondelete="RESTRICT",
        ),
    )

    op.create_table(
        "user_roles",
        sa.Column("user_id", sa.BigInteger(), primary_key=True),
        sa.Column("role_id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "assigned_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("assigned_by", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_user_roles_user", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["role_id"], ["roles.id"], name="fk_user_roles_role", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["assigned_by"],
            ["users.id"],
            name="fk_user_roles_assigned_by",
            ondelete="SET NULL",
        ),
    )

    op.create_table(
        "interests",
        sa.Column(
            "id", sa.Integer().with_variant(sa.BigInteger(), "postgresql"), primary_key=True
        ),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name_en", sa.String(length=64), nullable=True),
        sa.Column("name_ru", sa.String(length=64), nullable=True),
        sa.UniqueConstraint("code", name="uq_interests_code"),
    )

    op.create_table(
        "user_interests",
        sa.Column("user_id", sa.BigInteger(), primary_key=True),
        sa.Column("interest_id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "source", sa.String(length=16), nullable=False, server_default="admin"
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_user_interests_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["interest_id"],
            ["interests.id"],
            name="fk_user_interests_interest",
            ondelete="RESTRICT",
        ),
    )


def downgrade() -> None:
    op.drop_table("user_interests")
    op.drop_table("interests")
    op.drop_table("user_roles")
    op.drop_table("role_permissions")
    op.drop_table("permissions")
    op.drop_table("roles")
    op.drop_table("telegram_accounts")
    op.drop_table("users")
