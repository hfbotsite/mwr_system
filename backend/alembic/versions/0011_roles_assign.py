"""roles_assign: permission v5 + matrix reconcile

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-24

MVP-007 (Web Admin, ADMIN_PANEL.md): adds the ``roles:assign`` permission
(owner only) for assigning and revoking user roles, then reconciles the
RBAC matrix to v5 via the single source of truth (app.models.seed).
Matrix changes go through DECISION_LOG (D-021 pattern; D-024 records v5).

Portable: no DDL beyond seed rows.
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import delete, select

from app.models.identity import Permission, Role, role_permissions
from app.models.seed import seed_identity_sync

# revision identifiers, used by Alembic.
revision: str = "0011"
down_revision: Union[str, None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_PERMISSIONS: list[str] = ["roles:assign"]


def upgrade() -> None:
    # seed_identity_sync inserts missing permissions and reconciles the
    # role_permissions matrix (v5: roles:assign -> owner).
    seed_identity_sync(op.get_bind())


def downgrade() -> None:
    """Remove the v5 grant pair, then the permission row.

    ``roles:assign`` is owner-only, so removing the single owner pair and
    the permission row restores the v4 matrix exactly (the reconcile in
    seed_identity_sync never touched other pairs for this change).
    """
    bind = op.get_bind()

    perm_id = bind.execute(
        select(Permission.id).where(Permission.code == "roles:assign")
    ).scalar_one_or_none()
    if perm_id is None:
        return

    owner_id = bind.execute(
        select(Role.id).where(Role.code == "owner")
    ).scalar_one_or_none()
    if owner_id is not None:
        bind.execute(
            delete(role_permissions).where(
                role_permissions.c.role_id == owner_id,
                role_permissions.c.permission_id == perm_id,
            )
        )

    bind.execute(delete(Permission).where(Permission.id == perm_id))
