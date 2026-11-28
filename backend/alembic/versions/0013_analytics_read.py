"""analytics_read: permission v7 + matrix reconcile

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-24

MVP-009 (KPI_DICTIONARY/FUNNEL_ANALYTICS/CAMPAIGN_ANALYTICS/TEAM_ANALYTICS/
RETENTION_ANALYTICS/REPORTING.md): adds the ``analytics:read`` permission
(owner / team_manager / analyst — ТЗ §4.14, §4.8 «Analyst — разрешённая
аналитика») and reconciles the RBAC matrix to v7 (DECISION_LOG D-026 pattern,
record added at merge).

Portable: no DDL beyond seed rows.
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import delete, select

from app.models.identity import Permission, Role, role_permissions
from app.models.seed import seed_identity_sync

# revision identifiers, used by Alembic.
revision: str = "0013"
down_revision: Union[str, None] = "0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_PERMISSIONS: list[str] = ["analytics:read"]
GRANTED_ROLES: list[str] = ["owner", "team_manager", "analyst"]


def upgrade() -> None:
    seed_identity_sync(op.get_bind())


def downgrade() -> None:
    bind = op.get_bind()
    perm_id = bind.execute(
        select(Permission.id).where(Permission.code == "analytics:read")
    ).scalar_one_or_none()
    if perm_id is None:
        return
    role_ids = bind.execute(
        select(Role.id).where(Role.code.in_(GRANTED_ROLES))
    ).scalars().all()
    for role_id in role_ids:
        bind.execute(
            delete(role_permissions).where(
                role_permissions.c.role_id == role_id,
                role_permissions.c.permission_id == perm_id,
            )
        )
    bind.execute(delete(Permission).where(Permission.id == perm_id))
