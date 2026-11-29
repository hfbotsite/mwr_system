"""Content Intelligence models (MVP-008).

Pipeline state machine (CONTENT_SOURCES/AUTO_PUBLISHING.md, ТЗ §4.11):

    source (rss/manual) --ingest--> content_item (discovered)
        --classify--> classified
        --compose/translate--> draft
        --publish request--> content_publication (gates):
            auto          -> approved (bot delivers) | blocked
            conditional   -> pending (approve -> approved) | blocked
            manual_review -> pending (approve -> approved)
    blocked/rejected publications stay in the audit trail (append-only).

Compliance gates (PUBLICATION_GATES.md, MVP-008): income-claims keyword
scan; Independent Distributor attribution required for auto/conditional;
media assets with rights_status != 'confirmed' block auto publication.
"""

from datetime import datetime, time

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Numeric, String, Text, Time, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin
from app.models.identity import BIGINT_PK


class ContentSource(TimestampMixin, Base):
    """Allowed monitoring source (D-009: the registry starts EMPTY — the
    owner adds sources manually; the pipeline processes active ones only)."""

    __tablename__ = "content_sources"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16), default="rss")  # rss | manual
    url: Mapped[str | None] = mapped_column(String(500))
    language: Mapped[str | None] = mapped_column(String(8))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Daily delivery window (UTC, MVP-016): NULL/NULL = round-the-clock.
    publish_from: Mapped[time | None] = mapped_column(Time(), nullable=True)
    publish_to: Mapped[time | None] = mapped_column(Time(), nullable=True)
    created_by: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("users.id", ondelete="SET NULL")
    )


class ContentItem(TimestampMixin, Base):
    """One ingested (or manually composed) content item."""

    __tablename__ = "content_items"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    source_id: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("content_sources.id", ondelete="SET NULL"), index=True
    )
    external_url: Mapped[str | None] = mapped_column(String(1000), unique=True)
    title: Mapped[str] = mapped_column(String(500))
    body_text: Mapped[str] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(8))
    topic: Mapped[str | None] = mapped_column(String(40))
    audience: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(20), default="discovered", index=True)
    original_published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    created_by: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("users.id", ondelete="SET NULL")
    )


class MediaAsset(TimestampMixin, Base):
    """Media asset attached to a content item with its rights registry state
    (MEDIA_RIGHTS.md: publication without confirmed rights is forbidden)."""

    __tablename__ = "media_assets"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    content_item_id: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("content_items.id", ondelete="SET NULL"), index=True
    )
    file_key: Mapped[str] = mapped_column(String(255))
    rights_status: Mapped[str] = mapped_column(String(16), default="unknown")
    rights_note: Mapped[str | None] = mapped_column(String(255))
    created_by: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("users.id", ondelete="SET NULL")
    )


class ContentTranslation(TimestampMixin, Base):
    """Manual (until D-008) RU/EN adaptation of a content item."""

    __tablename__ = "content_translations"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    content_item_id: Mapped[int] = mapped_column(
        BIGINT_PK, ForeignKey("content_items.id", ondelete="RESTRICT"), index=True
    )
    language: Mapped[str] = mapped_column(String(8))
    title: Mapped[str] = mapped_column(String(500))
    body_text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft | ready
    created_by: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("users.id", ondelete="SET NULL")
    )

    __table_args__ = (
        # one translation per (item, language) — current-state upsert
        UniqueConstraint(
            "content_item_id", "language", name="uq_content_translations_item_lang"
        ),
    )


class PublishingChannel(TimestampMixin, Base):
    """Delivery channel (telegram RU/EN; created/managed by the owner)."""

    __tablename__ = "publishing_channels"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    kind: Mapped[str] = mapped_column(String(16), default="telegram")
    chat_id: Mapped[str] = mapped_column(String(64))
    language: Mapped[str | None] = mapped_column(String(8))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Daily delivery window (UTC, MVP-016): NULL/NULL = round-the-clock.
    publish_from: Mapped[time | None] = mapped_column(Time(), nullable=True)
    publish_to: Mapped[time | None] = mapped_column(Time(), nullable=True)
    created_by: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("users.id", ondelete="SET NULL")
    )


class ContentPublication(TimestampMixin, Base):
    """Append-only publication attempt with mode + gate outcome."""

    __tablename__ = "content_publications"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    content_item_id: Mapped[int] = mapped_column(
        BIGINT_PK, ForeignKey("content_items.id", ondelete="RESTRICT"), index=True
    )
    translation_id: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("content_translations.id", ondelete="SET NULL")
    )
    channel_id: Mapped[int] = mapped_column(
        BIGINT_PK, ForeignKey("publishing_channels.id", ondelete="RESTRICT")
    )
    mode: Mapped[str] = mapped_column(String(20))  # auto | conditional | manual_review
    status: Mapped[str] = mapped_column(
        String(20), default="pending", index=True
    )  # pending | approved | published | blocked | failed | rejected
    blocked_reason: Mapped[str | None] = mapped_column(String(255))
    published_message_id: Mapped[str | None] = mapped_column(String(64))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("users.id", ondelete="SET NULL")
    )


class CampaignExpense(TimestampMixin, Base):
    """Campaign expense fact, append-only (D-013 interim: original currency
    is stored as-is; aggregation groups by currency without conversion).

    Attached to a share link (the attribution grain). Corrections are new
    rows with a note — financial facts are never updated or deleted.
    """

    __tablename__ = "campaign_expenses"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    share_link_id: Mapped[int] = mapped_column(
        BIGINT_PK, ForeignKey("share_links.id", ondelete="RESTRICT"), index=True
    )
    amount: Mapped[object] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3))
    expense_date: Mapped[object] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(255))
    created_by: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("users.id", ondelete="SET NULL")
    )
