"""D-079 (owner, 19.12.2026): the AI publishing pipeline.

The pipeline is an orchestrator over the existing Studio machinery: it
picks the deficit category of the channel content model (D-078), gathers
material from owner-approved sources, generates the RU post with the LLM
(D-008 adapter) and its EN translation, attaches source media, creates
the RU+EN publications through the SAME compliance gates and delivers
them once a day inside the owner-configured time range. The owner only
toggles the pipeline on/off — no human in the daily loop (D-016 auto
mode: everything still passes the D-048/D-049 gates; nothing publishes
without the Independent Distributor attribution).
"""

from datetime import date, datetime, time
from typing import Optional

from sqlalchemy import (
    Boolean,
    true as sa_true,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin
from app.models.identity import BIGINT_PK  # sqlite-variant INTEGER PK


class AiSource(TimestampMixin, Base):
    """One owner-approved source of the pipeline (closes D-009: the
    registry of allowed sources is exactly this table; an empty registry
    means the pipeline gathers nothing). Media downloaded from an
    approved source is rights-confirmed by the owner's approval decision
    (D-079; AGENTS.md invariant 5 is satisfied by THIS registry — the
    owner approves each source explicitly)."""

    __tablename__ = "ai_sources"
    __table_args__ = (
        UniqueConstraint("kind", "handle", name="uq_ai_sources_kind_handle"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    # telegram | instagram | rss | manual
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    # the handle without the platform prefix: "wti_ru", "mwrlife", …
    handle: Mapped[str] = mapped_column(String(255), nullable=False)
    label: Mapped[str | None] = mapped_column(String(255))
    # text_media | text_only | media_only — what the pipeline may take
    usage_mode: Mapped[str] = mapped_column(String(16), default="text_media")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    note: Mapped[str | None] = mapped_column(String(500))


class AiPipelineSettings(TimestampMixin, Base):
    """Singleton row (id=1): the owner-facing switch and schedule. The
    time range is TEAM-LOCAL wall-clock time (Moscow, UTC+3 fixed — no
    DST), stored as local times and converted to UTC by the service."""

    __tablename__ = "ai_pipeline_settings"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    publish_from_local: Mapped[time] = mapped_column(
        Time, nullable=False, default=time(11, 0), server_default="11:00:00"
    )
    publish_to_local: Mapped[time] = mapped_column(
        Time, nullable=False, default=time(14, 0), server_default="14:00:00"
    )
    # one post per day: a random moment inside the range, planned for the
    # day when the first tick of that day happens (None = plan on demand)
    planned_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # a source/media used within this many days is not reused (diversity)
    diversity_days: Mapped[int] = mapped_column(Integer, default=14, nullable=False)
    # D-093 (owner, 21.12.2026): the master toggle next to «Выполнить
    # сейчас» — off: the run takes the freshest material without the
    # content-model category balancing (item stays uncategorized)
    follow_content_model: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    # --- per-block tuning (D-079a, owner request 19.12.2026) ---
    # topic block: the content-mix lookback window
    topic_lookback_days: Mapped[int] = mapped_column(
        Integer, default=30, nullable=False, server_default="30"
    )
    # source block: the shortest usable message text
    source_min_text_len: Mapped[int] = mapped_column(
        Integer, default=40, nullable=False, server_default="40"
    )
    # source block (D-087a): the category-keyword filter can be relaxed —
    # when off, the freshest item is taken regardless of its topic
    require_topic_match: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False, server_default=sa_true()
    )
    # generate block: the owner-editable prompt template; NULL = built-in.
    # Placeholders: {category_label}, {source_text}, {limit} — {source_text}
    # is mandatory (validated in the API).
    prompt_template: Mapped[str | None] = mapped_column(Text)
    # media block
    media_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    media_max_photos: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    # publish block: an optional CTA line (passes the same gates: income
    # scan + caption budget — request_publication checks both)
    cta_text: Mapped[str | None] = mapped_column(String(500))
    updated_by: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("users.id", ondelete="SET NULL")
    )


class AiSourceMedia(TimestampMixin, Base):
    """D-085: an owner-uploaded blank («своя заготовка») attached to a
    manual source. The pipeline consumes each blank once (used_at) and
    registers it as a confirmed-rights MediaAsset of the generated item
    (an owner upload = staff upload, D-027 invariant)."""

    __tablename__ = "ai_source_media"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    source_id: Mapped[int] = mapped_column(
        BIGINT_PK, ForeignKey("ai_sources.id", ondelete="CASCADE"), index=True
    )
    file_key: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(16), default="photo")
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AiRun(TimestampMixin, Base):
    """One pipeline run (manual or scheduled) with its outcome."""

    __tablename__ = "ai_runs"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    run_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    # manual | schedule
    trigger: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    # running | success | failed | skipped
    status: Mapped[str] = mapped_column(String(16), default="running", index=True)
    topic: Mapped[str | None] = mapped_column(String(40))
    source_id: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("ai_sources.id", ondelete="SET NULL")
    )
    content_item_id: Mapped[int | None] = mapped_column(
        BIGINT_PK, ForeignKey("content_items.id", ondelete="SET NULL")
    )
    # comma-separated publication statuses (ru:published,en:published …)
    detail: Mapped[str | None] = mapped_column(String(1000))
    error: Mapped[str | None] = mapped_column(Text)
    # D-090: full run log (per-source diagnostics, step details) shown in
    # the pop-up report on the page
    log: Mapped[str | None] = mapped_column(Text)


class AiRunStep(TimestampMixin, Base):
    """Per-step journal of a run (the n8n-style block statuses on the
    page)."""

    __tablename__ = "ai_run_steps"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    run_id: Mapped[int] = mapped_column(
        BIGINT_PK, ForeignKey("ai_runs.id", ondelete="CASCADE"), index=True
    )
    # topic | source | generate | media | publish | deliver
    step: Mapped[str] = mapped_column(String(24), nullable=False)
    # ok | error | skipped
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)
