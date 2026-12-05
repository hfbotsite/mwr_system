"""Marketing module: share links + touch events (MVP-004).

Business rules: ATTRIBUTION_MODEL.md (D-015, D-015a), DEEP_LINKS.md,
LEAD_MANAGEMENT.md. ``ShareLink`` is a generated tagged link owned by a
referrer (partner / user / system); ``TouchEvent`` is an Analytics-area
record of one arrival through a link (denormalized attribution fields so
campaign edits never rewrite history).

Portability rules apply: cross-database types only, server-side
timestamps via CURRENT_TIMESTAMP.
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.identity import BIGINT_PK

LINK_SOURCES = (
    "instagram",
    "facebook",
    "tiktok",
    "youtube",
    "telegram",
    "seo",
    "forum",
    "publication",  # CTA campaign link of a content publication (D-035 Этап C)
    "other",
)
# 'direct' never appears on a share link — it is the no-link case in
# touch events / lead routing (ATTRIBUTION_MODEL §5).
LINK_REFERRER_TYPES = ("partner", "user", "system")
DESTINATION_FUNNELS = ("customer", "partner")


class ShareLink(Base):
    """A generated tagged link (D-015 Share Links).

    ``code`` is the deep-link payload (``?start=<code>``) — a short
    unambiguous alphabet string generated with ``secrets`` and retried on
    a unique-constraint collision. Deactivation is soft: ``is_active=False``
    keeps history intact while the code stops creating touch events /
    leads (treated as direct by the bot).
    """

    __tablename__ = "share_links"
    __table_args__ = (Index("ix_share_links_referrer_user", "referrer_user_id"),)

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    code: Mapped[str] = mapped_column(String(24), unique=True, nullable=False)
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    campaign: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    ad_group: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    creative: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    language: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    destination_funnel: Mapped[Optional[str]] = mapped_column(
        String(16), nullable=True
    )
    referrer_type: Mapped[str] = mapped_column(String(16), nullable=False)
    referrer_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # Public social-network handle of the referrer, when explicitly passed
    # with the link parameters (D-015 level 4; PRIVACY_AND_CONSENT applies).
    referrer_handle: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    post: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class TouchEvent(Base):
    """One recorded arrival (D-015 Touch Events, Analytics area).

    Attribution fields are denormalized from the share link at touch time
    so later link edits/deletions never rewrite recorded history. The raw
    payload string is stored as received (truncated to 255). Either a
    telegram_user_id or a platform user_id is present depending on how far
    identity-resolution has progressed; a touch for a not-yet-known
    visitor keeps the Telegram id only.
    """

    __tablename__ = "touch_events"
    __table_args__ = (
        Index("ix_touch_events_created", "created_at"),
        Index("ix_touch_events_share_link", "share_link_id"),
        Index("ix_touch_events_user", "user_id"),
        # Explicit name = migration 0008 (create_all must match it exactly;
        # index=True would generate ix_touch_events_telegram_user_id).
        Index("ix_touch_events_telegram_user", "telegram_user_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    share_link_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("share_links.id", ondelete="SET NULL"), nullable=True
    )
    telegram_user_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, nullable=True
    )
    user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    raw_payload: Mapped[str] = mapped_column(String(255), nullable=False)
    source: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    campaign: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    creative: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    language: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    post: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    referrer_type: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    referrer_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
