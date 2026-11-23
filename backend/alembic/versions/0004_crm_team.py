"""crm_team: teams, team_memberships, leads, funnel_stages,
user_funnel_stage_history; permissions v2 + matrix reconcile

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-23

MVP-002 (ROLES_AND_PERMISSIONS.md / LEAD_MANAGEMENT.md / TEAM_HIERARCHY.md):

* new CRM tables — teams, team_memberships, leads, funnel_stages (reference),
  user_funnel_stage_history (append-only);
* 7 new permissions (teams:read, teams:manage, leads:read, leads:create,
  leads:assign, funnel:read, funnel:write) and full RBAC matrix reconcile;
* funnel stage reference data (customer — 10, partner — 9).

Portable types only: Integer-with-variant PKs, CURRENT_TIMESTAMP defaults,
no PostgreSQL-specific constructs.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.models.seed import PERMISSIONS, seed_crm_sync

# revision identifiers, used by Alembic.
revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_PERMISSIONS: list[str] = [
    code
    for code in PERMISSIONS
    if code not in ("roles:read", "users:read", "users:write")
]


def upgrade() -> None:
    op.create_table(
        "teams",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("owner_user_id", sa.BigInteger(), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["owner_user_id"], ["users.id"], name="fk_teams_owner_user", ondelete="RESTRICT"
        ),
    )
    op.create_index("ix_teams_owner_user", "teams", ["owner_user_id"])

    op.create_table(
        "team_memberships",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("team_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("team_role", sa.String(length=16), nullable=False),
        sa.Column(
            "joined_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["team_id"], ["teams.id"], name="fk_team_memberships_team", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_team_memberships_user", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("team_id", "user_id", name="uq_team_memberships_team_user"),
    )
    op.create_index("ix_team_memberships_team", "team_memberships", ["team_id"])
    op.create_index("ix_team_memberships_user", "team_memberships", ["user_id"])

    op.create_table(
        "leads",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("type", sa.String(length=16), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("assigned_user_id", sa.BigInteger(), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_leads_user", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["assigned_user_id"],
            ["users.id"],
            name="fk_leads_assigned_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name="fk_leads_created_by", ondelete="SET NULL"
        ),
    )
    op.create_index("ix_leads_user", "leads", ["user_id"])
    op.create_index("ix_leads_assigned_user", "leads", ["assigned_user_id"])

    op.create_table(
        "funnel_stages",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("funnel_type", sa.String(length=16), nullable=False),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name_en", sa.String(length=64), nullable=True),
        sa.Column("name_ru", sa.String(length=64), nullable=True),
        sa.UniqueConstraint("funnel_type", "code", name="uq_funnel_stages_type_code"),
    )

    op.create_table(
        "user_funnel_stage_history",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("funnel_type", sa.String(length=16), nullable=False),
        sa.Column("stage_code", sa.String(length=40), nullable=False),
        sa.Column(
            "entered_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("changed_by", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_ufsh_user", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["changed_by"], ["users.id"], name="fk_ufsh_changed_by", ondelete="SET NULL"
        ),
    )
    op.create_index(
        "ix_ufsh_user_funnel", "user_funnel_stage_history", ["user_id", "funnel_type"]
    )
    op.create_index("ix_ufsh_user", "user_funnel_stage_history", ["user_id"])

    # Insert new permissions, reconcile role_permissions to matrix v2, and
    # seed the funnel stage reference data (single source of truth in
    # app.models.seed).
    seed_crm_sync(op.get_bind())


def downgrade() -> None:
    # Downgrade restores schema but not the exact 0003 seed state
    # (permissions inserted by 0002 seed are removed here; full state
    # converges on re-upgrade) — accepted simplification (review MVP-002).
    bind = op.get_bind()

    op.drop_index("ix_ufsh_user", table_name="user_funnel_stage_history")
    op.drop_index("ix_ufsh_user_funnel", table_name="user_funnel_stage_history")
    op.drop_table("user_funnel_stage_history")
    op.drop_table("funnel_stages")
    op.drop_index("ix_leads_assigned_user", table_name="leads")
    op.drop_index("ix_leads_user", table_name="leads")
    op.drop_table("leads")
    op.drop_index("ix_team_memberships_user", table_name="team_memberships")
    op.drop_index("ix_team_memberships_team", table_name="team_memberships")
    op.drop_table("team_memberships")
    op.drop_index("ix_teams_owner_user", table_name="teams")
    op.drop_table("teams")

    # Remove the MVP-002 permissions and their matrix grants. Pairs first
    # (RESTRICT FK from role_permissions), then the permission rows.
    for code in NEW_PERMISSIONS:
        bind.execute(
            sa.text(
                "DELETE FROM role_permissions WHERE permission_id = "
                "(SELECT id FROM permissions WHERE code = :code)"
            ),
            {"code": code},
        )
        bind.execute(
            sa.text("DELETE FROM permissions WHERE code = :code"), {"code": code}
        )
