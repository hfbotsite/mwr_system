"""Operations module: notification outbox (MVP-004).

Pattern: API/bot write ``pending`` rows; the router-bot process polls the
outbox every few seconds, delivers through the Telegram Bot API and marks
the row ``sent`` / ``failed`` (with a short error). Delivery is
therefore decoupled from request handling and retryable — TELEGRAM_INTEGRATION.md.
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.identity import BIGINT_PK

NOTIFICATION_STATUSES = ("pending", "sent", "failed")


class Notification(Base):
    """One outbound personal notification (outbox row).

    ``user_id`` is RESTRICT (a notification never outlives its user
    record); ``text`` is the final message body (max 4000, the Telegram
    message limit is 4096). ``error`` is filled only for ``failed`` rows
    (truncated to 255).
    """

    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user", "user_id"),)

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    text: Mapped[str] = mapped_column(String(4000), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending"
    )
    error: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    sent_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
