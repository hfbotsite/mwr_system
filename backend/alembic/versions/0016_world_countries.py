"""countries: rest-of-world registry completion (owner request 29.11.2026)

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-29

Adds the countries missing from the D-004 launch geography (status
"research", mwr_availability "unknown") so the registry covers the whole
ISO world. Insert-if-missing: existing owner-managed rows are untouched.
"""
from typing import Sequence, Union

from alembic import op

from app.models.seed import seed_world_countries_sync

revision: str = "0016"
down_revision: Union[str, None] = "0015"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    seed_world_countries_sync(op.get_bind())


def downgrade() -> None:
    # Registry completion is data-only: removing rows would risk deleting
    # owner-managed statuses, so the downgrade is a no-op.
    pass
