"""ai_pipeline: sources, settings singleton, run journal; ai_pipeline:manage (D-079)

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-19
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.models.seed import seed_identity_sync

revision: str = "0033"
down_revision: Union[str, None] = "0032"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ai_sources",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("handle", sa.String(255), nullable=False),
        sa.Column("label", sa.String(255)),
        sa.Column("language", sa.String(8)),
        sa.Column("usage_mode", sa.String(16), nullable=False, server_default="text_media"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("note", sa.String(500)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("kind", "handle", name="uq_ai_sources_kind_handle"),
    )
    op.create_table(
        "ai_pipeline_settings",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("publish_from_local", sa.Time(), nullable=False, server_default="11:00:00"),
        sa.Column("publish_to_local", sa.Time(), nullable=False, server_default="14:00:00"),
        sa.Column("planned_at_utc", sa.DateTime(timezone=True)),
        sa.Column("diversity_days", sa.Integer(), nullable=False, server_default="14"),
        sa.Column(
            "updated_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "ai_runs",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("run_date", sa.Date(), nullable=False, index=True),
        sa.Column("trigger", sa.String(16), nullable=False, server_default="manual"),
        sa.Column("status", sa.String(16), nullable=False, server_default="running", index=True),
        sa.Column("topic", sa.String(40)),
        sa.Column("source_id", sa.BigInteger(), sa.ForeignKey("ai_sources.id", ondelete="SET NULL")),
        sa.Column(
            "content_item_id",
            sa.BigInteger(),
            sa.ForeignKey("content_items.id", ondelete="SET NULL"),
        ),
        sa.Column("detail", sa.String(1000)),
        sa.Column("error", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "ai_run_steps",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("run_id", sa.BigInteger(), sa.ForeignKey("ai_runs.id", ondelete="CASCADE"), index=True, nullable=False),
        sa.Column("step", sa.String(24), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("detail", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    # Insert-if-missing permission + the full role_permissions reconcile
    # (same call as migrations 0002/0005/0031).
    seed_identity_sync(op.get_bind())


def downgrade() -> None:
    op.drop_table("ai_run_steps")
    op.drop_table("ai_runs")
    op.drop_table("ai_pipeline_settings")
    op.drop_table("ai_sources")
    from sqlalchemy import delete, select

    from app.models.identity import Permission, role_permissions

    bind = op.get_bind()
    permission_id = bind.execute(
        select(Permission.id).where(Permission.code == "ai_pipeline:manage")
    ).scalar()
    if permission_id is not None:
        bind.execute(
            delete(role_permissions).where(
                role_permissions.c.permission_id == permission_id
            )
        )
        bind.execute(delete(Permission).where(Permission.id == permission_id))
