"""intents + user_intents + ai_results: five product intents, intent
fixation, AI call journal

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-23

MVP-005 (INTENT_DETECTION.md / INTENT_ENGINE.md / AI_GUARDRAILS.md,
ТЗ §4.2 / §4.12):

* new ``intents`` reference — exactly the five product intents
  (BUSINESS_REQUIREMENTS §1), insert-if-missing seed;
* new ``user_intents`` — the user's CURRENT intent state (self-declaration
  via the bot / manager marking later), UNIQUE(user_id, intent_id);
  re-fixation updates the row (no history — proposals live in ai_results);
* new ``ai_results`` — append-only journal of every IntentEngine call
  (ТЗ §4.12: input, output, model, time, confidence, review outcome,
  block reason).

No RBAC changes: the permission matrix stays at v4 (16 permissions /
47 grants). Qualification/funnel-stage triggers are NOT added (D-010 open).

Portable types only: Integer-with-variant PKs, CURRENT_TIMESTAMP defaults,
no PostgreSQL-specific constructs.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.models.seed import seed_intents_sync

# revision identifiers, used by Alembic.
revision: str = "0009"
down_revision: Union[str, None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "intents",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name_en", sa.String(length=64), nullable=True),
        sa.Column("name_ru", sa.String(length=64), nullable=True),
        sa.UniqueConstraint("code", name="uq_intents_code"),
    )

    op.create_table(
        "user_intents",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("intent_id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_user_intents_user", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["intent_id"],
            ["intents.id"],
            name="fk_user_intents_intent",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("user_id", "intent_id", name="uq_user_intents_pair"),
    )
    op.create_index("ix_user_intents_intent", "user_intents", ["intent_id"])

    op.create_table(
        "ai_results",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("task_type", sa.String(length=40), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("input_text", sa.String(length=1000), nullable=True),
        sa.Column("output_json", sa.String(length=500), nullable=True),
        # 120 (review MVP-005a): room for future LLM provider model ids.
        sa.Column("model", sa.String(length=120), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        sa.Column("blocked_reason", sa.String(length=255), nullable=True),
        sa.Column("review_status", sa.String(length=16), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_ai_results_user", ondelete="SET NULL"
        ),
    )
    op.create_index(
        "ix_ai_results_task_created", "ai_results", ["task_type", "created_at"]
    )

    # Seed the five intents (single source of truth in app.models.seed).
    seed_intents_sync(op.get_bind())


def downgrade() -> None:
    op.drop_index("ix_ai_results_task_created", table_name="ai_results")
    op.drop_table("ai_results")
    op.drop_index("ix_user_intents_intent", table_name="user_intents")
    op.drop_table("user_intents")
    op.drop_table("intents")
