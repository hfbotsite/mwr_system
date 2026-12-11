"""leads:delete permission for owner and team_manager (D-071)

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-11
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import delete, select

from app.models.identity import Permission, role_permissions
from app.models.seed import seed_identity_sync

revision: str = "0031"
down_revision: Union[str, None] = "0030"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Insert-if-missing for the permission, then the full role_permissions
    # reconcile to the declared matrix (same call as migrations 0002/0005).
    seed_identity_sync(op.get_bind())


def downgrade() -> None:
    bind = op.get_bind()
    permission_id = bind.execute(
        select(Permission.id).where(Permission.code == "leads:delete")
    ).scalar()
    if permission_id is not None:
        bind.execute(
            delete(role_permissions).where(
                role_permissions.c.permission_id == permission_id
            )
        )
        bind.execute(delete(Permission).where(Permission.id == permission_id))
