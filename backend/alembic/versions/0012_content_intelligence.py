"""content_intelligence: content_sources, content_items, media_assets,
content_translations, publishing_channels, content_publications;
permissions v6 + matrix reconcile

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-24

MVP-008 (CONTENT_SOURCES/AUTO_PUBLISHING/MEDIA_RIGHTS/PUBLICATION_GATES.md):
Content Intelligence pipeline core. Portable types only.

* content_sources — EMPTY by design (D-009 open): the owner adds allowed
  sources manually; the pipeline processes active ones only.
* content_publications — append-only attempts; delivery status is
  operational state updated by the bot outbox loop.
* 3 new permissions (content:read, content:manage, content:publish) and
  full RBAC matrix reconcile to v6 (D-024 pattern).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.models.seed import seed_identity_sync

# revision identifiers, used by Alembic.
revision: str = "0012"
down_revision: Union[str, None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BIGINT_PK = sa.Integer().with_variant(sa.BigInteger(), "postgresql")
BIGINT_FK = sa.BigInteger()
TS = sa.DateTime(timezone=True)
NOW = sa.text("CURRENT_TIMESTAMP")


def _id_column() -> sa.Column:
    return sa.Column("id", BIGINT_PK, primary_key=True)


def upgrade() -> None:
    op.create_table(
        "content_sources",
        _id_column(),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False, server_default="rss"),
        sa.Column("url", sa.String(length=500), nullable=True),
        sa.Column("language", sa.String(length=8), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", BIGINT_FK, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.Column("updated_at", TS, nullable=False, server_default=NOW),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name="fk_content_sources_creator",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("code", name="uq_content_sources_code"),
    )

    op.create_table(
        "content_items",
        _id_column(),
        sa.Column("source_id", BIGINT_FK, nullable=True),
        sa.Column("external_url", sa.String(length=1000), nullable=True),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=True),
        sa.Column("topic", sa.String(length=40), nullable=True),
        sa.Column("audience", sa.String(length=16), nullable=True),
        sa.Column(
            "status", sa.String(length=20), nullable=False, server_default="discovered"
        ),
        sa.Column("original_published_at", TS, nullable=True),
        sa.Column("created_by", BIGINT_FK, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.Column("updated_at", TS, nullable=False, server_default=NOW),
        sa.ForeignKeyConstraint(
            ["source_id"], ["content_sources.id"], name="fk_content_items_source",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name="fk_content_items_creator",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("external_url", name="uq_content_items_external_url"),
    )
    op.create_index(
        "ix_content_items_source", "content_items", ["source_id"]
    )
    op.create_index("ix_content_items_status", "content_items", ["status"])

    op.create_table(
        "media_assets",
        _id_column(),
        sa.Column("content_item_id", BIGINT_FK, nullable=True),
        sa.Column("file_key", sa.String(length=255), nullable=False),
        sa.Column(
            "rights_status", sa.String(length=16), nullable=False, server_default="unknown"
        ),
        sa.Column("rights_note", sa.String(length=255), nullable=True),
        sa.Column("created_by", BIGINT_FK, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.Column("updated_at", TS, nullable=False, server_default=NOW),
        sa.ForeignKeyConstraint(
            ["content_item_id"], ["content_items.id"], name="fk_media_assets_item",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name="fk_media_assets_creator",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_media_assets_item", "media_assets", ["content_item_id"])

    op.create_table(
        "content_translations",
        _id_column(),
        sa.Column("content_item_id", BIGINT_FK, nullable=False),
        sa.Column("language", sa.String(length=8), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
        sa.Column("created_by", BIGINT_FK, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.Column("updated_at", TS, nullable=False, server_default=NOW),
        sa.ForeignKeyConstraint(
            ["content_item_id"], ["content_items.id"], name="fk_content_tr_item",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name="fk_content_tr_creator",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint(
            "content_item_id", "language", name="uq_content_translations_item_lang"
        ),
    )
    op.create_index("ix_content_tr_item", "content_translations", ["content_item_id"])

    op.create_table(
        "publishing_channels",
        _id_column(),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False, server_default="telegram"),
        sa.Column("chat_id", sa.String(length=64), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", BIGINT_FK, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.Column("updated_at", TS, nullable=False, server_default=NOW),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name="fk_publishing_channels_creator",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("code", name="uq_publishing_channels_code"),
    )

    op.create_table(
        "content_publications",
        _id_column(),
        sa.Column("content_item_id", BIGINT_FK, nullable=False),
        sa.Column("translation_id", BIGINT_FK, nullable=True),
        sa.Column("channel_id", BIGINT_FK, nullable=False),
        sa.Column("mode", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("blocked_reason", sa.String(length=255), nullable=True),
        sa.Column("published_message_id", sa.String(length=64), nullable=True),
        sa.Column("published_at", TS, nullable=True),
        sa.Column("created_by", BIGINT_FK, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.Column("updated_at", TS, nullable=False, server_default=NOW),
        sa.ForeignKeyConstraint(
            ["content_item_id"], ["content_items.id"], name="fk_content_pub_item",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["translation_id"], ["content_translations.id"], name="fk_content_pub_tr",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["channel_id"], ["publishing_channels.id"], name="fk_content_pub_channel",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name="fk_content_pub_creator",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_content_pub_item", "content_publications", ["content_item_id"])
    op.create_index("ix_content_pub_status", "content_publications", ["status"])

    # Permissions v6 + matrix reconcile (content:* -> owner, content_manager).
    seed_identity_sync(op.get_bind())


def downgrade() -> None:
    # Remove the three v6 grant pairs and permissions first (RESTRICT-safe),
    # then the tables. Remaining matrix converges to v5 exactly: the three
    # content permissions were owner + content_manager grants only.
    bind = op.get_bind()
    from sqlalchemy import delete, select

    from app.models.identity import Permission, role_permissions

    pair_rows = bind.execute(
        select(role_permissions.c.role_id, role_permissions.c.permission_id)
        .join(
            Permission, Permission.id == role_permissions.c.permission_id
        )
        .where(Permission.code.in_(["content:read", "content:manage", "content:publish"]))
    ).all()
    from sqlalchemy import and_, or_

    if pair_rows:
        conditions = [
            and_(
                role_permissions.c.role_id == role_id,
                role_permissions.c.permission_id == perm_id,
            )
            for role_id, perm_id in pair_rows
        ]
        bind.execute(delete(role_permissions).where(or_(*conditions)))
    bind.execute(
        delete(Permission).where(
            Permission.code.in_(["content:read", "content:manage", "content:publish"])
        )
    )

    op.drop_index("ix_content_pub_status", table_name="content_publications")
    op.drop_index("ix_content_pub_item", table_name="content_publications")
    op.drop_table("content_publications")
    op.drop_table("publishing_channels")
    op.drop_index("ix_content_tr_item", table_name="content_translations")
    op.drop_table("content_translations")
    op.drop_index("ix_media_assets_item", table_name="media_assets")
    op.drop_table("media_assets")
    op.drop_index("ix_content_items_status", table_name="content_items")
    op.drop_index("ix_content_items_source", table_name="content_items")
    op.drop_table("content_items")
    op.drop_table("content_sources")
