"""leads: pool lead for people who showed interest in the bot before D-052 (D-057)

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0024"
down_revision: Union[str, None] = "0023"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # D-052 gave every person who shows interest in the bot a Central-pool
    # lead. People who did so before that rule get theirs here.
    op.execute(
        """
        INSERT INTO leads (type, user_id, assigned_user_id, assigned_at, created_by)
        SELECT 'central', u.id, NULL, NULL, NULL
        FROM users u
        WHERE NOT EXISTS (SELECT 1 FROM leads l WHERE l.user_id = u.id)
          AND (
            EXISTS (SELECT 1 FROM consultations c WHERE c.user_id = u.id)
            OR EXISTS (SELECT 1 FROM user_intents i WHERE i.user_id = u.id)
          )
        """
    )


def downgrade() -> None:
    # The backfilled leads cannot be told apart from manually created ones:
    # nothing is removed.
    pass
