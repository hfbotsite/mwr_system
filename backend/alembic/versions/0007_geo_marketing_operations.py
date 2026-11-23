"""geo_marketing_operations: countries, share_links, touch_events,
notifications; permissions v4 + matrix reconcile

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-23

MVP-004 (ROUTER_BOT_SPEC.md / DEEP_LINKS.md / ATTRIBUTION_MODEL.md D-015;
COUNTRY_MANAGEMENT.md D-004):

* new countries reference table (launch geography D-004, insert-if-missing
  seed, every country starts approved_for_promotion);
* new share_links (D-015 Share Links) and touch_events (Analytics area)
  tables; new notifications outbox table (Operations area);
* 4 new permissions (links:manage, countries:read, countries:manage,
  notifications:send) and full RBAC matrix reconcile to v4.

Portable types only: Integer-with-variant PKs, CURRENT_TIMESTAMP defaults,
no PostgreSQL-specific constructs.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.models.seed import seed_countries_sync, seed_identity_sync

# revision identifiers, used by Alembic.
revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_PERMISSIONS: list[str] = [
    "links:manage",
    "countries:read",
    "countries:manage",
    "notifications:send",
]


def upgrade() -> None:
    op.create_table(
        "countries",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("code", sa.String(length=2), nullable=False),
        sa.Column("name_en", sa.String(length=80), nullable=False),
        sa.Column("name_ru", sa.String(length=80), nullable=False),
        sa.Column("supported_languages", sa.String(length=60), nullable=True),
        sa.Column(
            "mwr_availability",
            sa.String(length=16),
            nullable=False,
            server_default="unknown",
        ),
        sa.Column(
            "promotion_status",
            sa.String(length=24),
            nullable=False,
            server_default="approved_for_promotion",
        ),
        sa.Column("market_priority", sa.Integer(), nullable=True),
        sa.Column("legal_restrictions", sa.String(length=255), nullable=True),
        sa.Column(
            "advertising_status",
            sa.String(length=16),
            nullable=False,
            server_default="allowed",
        ),
        sa.Column("notes", sa.String(length=500), nullable=True),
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
        sa.UniqueConstraint("code", name="uq_countries_code"),
    )

    op.create_table(
        "share_links",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("code", sa.String(length=24), nullable=False),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("campaign", sa.String(length=80), nullable=True),
        sa.Column("ad_group", sa.String(length=80), nullable=True),
        sa.Column("creative", sa.String(length=80), nullable=True),
        sa.Column("language", sa.String(length=8), nullable=True),
        sa.Column("destination_funnel", sa.String(length=16), nullable=True),
        sa.Column("referrer_type", sa.String(length=16), nullable=False),
        sa.Column("referrer_user_id", sa.BigInteger(), nullable=True),
        sa.Column("referrer_handle", sa.String(length=64), nullable=True),
        sa.Column("post", sa.String(length=120), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint("code", name="uq_share_links_code"),
        sa.ForeignKeyConstraint(
            ["referrer_user_id"],
            ["users.id"],
            name="fk_share_links_referrer_user",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name="fk_share_links_created_by",
            ondelete="SET NULL",
        ),
    )
    op.create_index(
        "ix_share_links_referrer_user", "share_links", ["referrer_user_id"]
    )

    op.create_table(
        "touch_events",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("share_link_id", sa.BigInteger(), nullable=True),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("raw_payload", sa.String(length=255), nullable=False),
        sa.Column("source", sa.String(length=40), nullable=True),
        sa.Column("campaign", sa.String(length=80), nullable=True),
        sa.Column("creative", sa.String(length=80), nullable=True),
        sa.Column("language", sa.String(length=8), nullable=True),
        sa.Column("post", sa.String(length=120), nullable=True),
        sa.Column("referrer_type", sa.String(length=16), nullable=True),
        sa.Column("referrer_user_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["share_link_id"],
            ["share_links.id"],
            name="fk_touch_events_share_link",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_touch_events_user", ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["referrer_user_id"],
            ["users.id"],
            name="fk_touch_events_referrer_user",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_touch_events_created", "touch_events", ["created_at"])
    op.create_index("ix_touch_events_share_link", "touch_events", ["share_link_id"])
    op.create_index("ix_touch_events_user", "touch_events", ["user_id"])

    op.create_table(
        "notifications",
        sa.Column(
            "id",
            sa.Integer().with_variant(sa.BigInteger(), "postgresql"),
            primary_key=True,
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("text", sa.String(length=4000), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("error", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_notifications_user",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_notifications_user", "notifications", ["user_id"])

    # Insert the MVP-004 permissions, reconcile role_permissions to matrix
    # v4, and seed the countries reference (single source of truth in
    # app.models.seed).
    bind = op.get_bind()
    seed_identity_sync(bind)
    seed_countries_sync(bind)


def downgrade() -> None:
    bind = op.get_bind()

    op.drop_index("ix_notifications_user", table_name="notifications")
    op.drop_table("notifications")
    op.drop_index("ix_touch_events_user", table_name="touch_events")
    op.drop_index("ix_touch_events_share_link", table_name="touch_events")
    op.drop_index("ix_touch_events_created", table_name="touch_events")
    op.drop_table("touch_events")
    op.drop_index("ix_share_links_referrer_user", table_name="share_links")
    op.drop_table("share_links")
    op.drop_table("countries")

    # Remove the MVP-004 permissions and their matrix grants. Pairs first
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
