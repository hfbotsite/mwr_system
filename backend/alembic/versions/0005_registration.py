"""registration: registration_verifications, consultations,
mentor_assignments; permissions v3 + matrix reconcile

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-23

MVP-003 (REGISTRATION_VERIFICATION.md / CUSTOMER_FUNNEL.md /
PARTNER_FUNNEL.md; ТЗ §4.6–§4.9):

* new registration tables — registration_verifications (append-only,
  7 statuses), consultations (fact of a consultation), mentor_assignments
  (history with ended_at closure on reassignment);
* 2 new permissions (registrations:read, registrations:verify) and full
  RBAC matrix reconcile to v3.

Portable types only: Integer-with-variant PKs, CURRENT_TIMESTAMP defaults,
no PostgreSQL-specific constructs.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.models.seed import seed_identity_sync

# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_PERMISSIONS: list[str] = ["registrations:read", "registrations:verify"]


def upgrade() -> None:
    op.create_table(
        "registration_verifications",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("referral_link", sa.String(length=500), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("changed_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_registration_verifications_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["changed_by"],
            ["users.id"],
            name="fk_registration_verifications_changed_by",
            ondelete="SET NULL",
        ),
    )
    op.create_index(
        "ix_reg_verif_user", "registration_verifications", ["user_id"]
    )

    op.create_table(
        "consultations",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "consultation_date",
            sa.DateTime(timezone=True),
            nullable=True,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("summary", sa.String(length=500), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_consultations_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name="fk_consultations_created_by",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_consultations_user", "consultations", ["user_id"])

    op.create_table(
        "mentor_assignments",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("mentor_user_id", sa.BigInteger(), nullable=False),
        sa.Column("assigned_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "assigned_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("end_note", sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_mentor_assignments_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["mentor_user_id"],
            ["users.id"],
            name="fk_mentor_assignments_mentor",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_by"],
            ["users.id"],
            name="fk_mentor_assignments_assigned_by",
            ondelete="SET NULL",
        ),
    )
    op.create_index(
        "ix_mentor_assignments_user", "mentor_assignments", ["user_id"]
    )
    op.create_index(
        "ix_mentor_assignments_mentor", "mentor_assignments", ["mentor_user_id"]
    )

    # Insert the MVP-003 permissions and reconcile role_permissions to the
    # declared matrix v3 (single source of truth in app.models.seed).
    seed_identity_sync(op.get_bind())


def downgrade() -> None:
    bind = op.get_bind()

    op.drop_index(
        "ix_mentor_assignments_mentor", table_name="mentor_assignments"
    )
    op.drop_index("ix_mentor_assignments_user", table_name="mentor_assignments")
    op.drop_table("mentor_assignments")
    op.drop_index("ix_consultations_user", table_name="consultations")
    op.drop_table("consultations")
    op.drop_index("ix_reg_verif_user", table_name="registration_verifications")
    op.drop_table("registration_verifications")

    # Remove the MVP-003 permissions and their matrix grants. Pairs first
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
