"""seed roles, permissions, role_permissions (idempotent)

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-23

Uses the single source of truth app.models.seed.seed_identity_sync so the
migration and the test suite cannot diverge.
"""
from typing import Sequence, Union

from alembic import op

from app.models.seed import seed_identity_sync

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    seed_identity_sync(op.get_bind())


def downgrade() -> None:
    # Reference data only; keep the schema. Removing system roles is not
    # supported because user_roles references them (ON DELETE RESTRICT).
    pass
