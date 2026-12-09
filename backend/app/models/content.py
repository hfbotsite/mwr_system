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

from datetime import date, datetime, time

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
)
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
    # D-061: photo | video, and the channel language the file is made for
    # (None = every channel; "ru"/"en" = only that language's channel — e.g.
    # a picture or a video with text in that language).
    kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="photo", server_default="photo"
    )
    language: Mapped[str | None] = mapped_column(String(8), nullable=True)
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
    # LLM token usage (MVP-017): NULL for manual translations.
    tokens_used: Mapped[int | None] = mapped_column(nullable=True)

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
    __table_args__ = (
        # Explicit name = migration 0020 (create_all must match it exactly;
        # index=True would generate ix_content_publications_cta_share_link_id).
        Index("ix_content_publications_cta_link", "cta_share_link_id"),
    )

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
    # CTA deep link (D-035 Этап C, owner request 03.12.2026): an optional
    # call-to-action line appended to the delivered message, linking back to
    # the bot through a campaign share link (returns tracked via TouchEvent).
    cta_text: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cta_share_link_id: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("share_links.id", ondelete="SET NULL")
    )
    # Approved-text snapshot (D-048): SHA-256 of the published title, body
    # and CTA line exactly as approved (auto gate or human). Re-queue
    # (resend) and delivery refuse text that no longer matches it.
    # NULL = approved before the snapshot existed → re-queue falls back to
    # the hard gates (D-047).
    approved_text_hash: Mapped[str | None] = mapped_column(
        String(64), nullable=True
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


class SchedulerTask(TimestampMixin, Base):
    """Organizer task of the post scheduler (D-033, owner request
    02.12.2026): a simple planning record tied to a date and optionally to
    a channel. First slice of the future Tasks module (ТЗ §4.13); assignees
    (D-034) model a user and/or a role code — statuses beyond done/open are
    deliberately not modeled yet."""

    __tablename__ = "scheduler_tasks"
    __table_args__ = (
        Index("ix_scheduler_tasks_date", "task_date"),
        Index("ix_scheduler_tasks_assignee", "assignee_user_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_date: Mapped[date] = mapped_column(Date, nullable=False)
    # D-065: execution time (the team's local wall clock); None only for
    # the tasks the system creates for itself (control, reminders).
    task_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    channel_id: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("publishing_channels.id", ondelete="SET NULL")
    )
    is_done: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("users.id", ondelete="SET NULL")
    )
    # Assignees (D-034): a specific user and/or a role code (display-level
    # reference without FK — custom roles are deletable, D-032).
    assignee_user_id: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("users.id", ondelete="SET NULL")
    )
    assignee_role_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
