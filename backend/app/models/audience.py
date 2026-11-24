"""Audience module: the five product intents + AI call journal (MVP-005).

Business rules: BUSINESS_REQUIREMENTS §1 (five intents), INTENT_DETECTION.md,
AI_GUARDRAILS.md (ТЗ §4.12). ``user_intents`` holds the user's CURRENT
intent state (self-declaration via the bot or a manager marking — Web
Admin later), NOT a history: re-fixing the same intent updates the row.
The proposal/decision history lives in ``ai_results`` (append-only journal
of every IntentEngine call — AI_ARCHITECTURE invariant: each call is logged
with input, output, model, time, confidence, review outcome, block reason).

Portability rules apply: cross-database types only, server-side timestamps
via CURRENT_TIMESTAMP.
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.identity import BIGINT_PK

# Where a user intent came from (``user_intents.source``). 'mini_app'
# arrives with MVP-006: an explicit choice inside the Telegram Mini App is
# the same self-declaration as a bot menu press (INTENT_DETECTION.md §2).
INTENT_SOURCES = ("bot", "admin", "ai", "mini_app")

# Review outcome of a proposed AI result (``ai_results.review_status``):
# NULL = not proposed to the user / not yet reviewed; 'pending' = proposal
# shown, awaiting the user's answer; 'confirmed' = the user accepted the
# proposal; 'corrected' = the user picked a different intent instead;
# 'rejected' = the user explicitly declined (reserved, no bot button yet).
AI_REVIEW_STATUSES = ("pending", "confirmed", "rejected", "corrected")

# AI task types logged in ai_results; 'intent_detection' arrives with
# MVP-005, further types (lead scoring, content...) come later.
AI_TASK_TYPES = ("intent_detection",)


class Intent(Base):
    """Reference of the five product intents (BUSINESS_REQUIREMENTS §1)."""

    __tablename__ = "intents"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name_en: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    name_ru: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class UserIntent(Base):
    """The user's CURRENT intent (self-declaration / manager marking).

    UNIQUE(user_id, intent_id); fixing the same intent again UPDATES the
    existing row (source/confidence/created_at) — current state, not
    history (AI proposal history is kept in ai_results).
    """

    __tablename__ = "user_intents"
    __table_args__ = (
        UniqueConstraint("user_id", "intent_id", name="uq_user_intents_pair"),
        Index("ix_user_intents_intent", "intent_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    intent_id: Mapped[int] = mapped_column(
        ForeignKey("intents.id", ondelete="RESTRICT"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="bot")
    # Only meaningful for source='ai' proposals; bot/admin fixation is a
    # fact (no confidence).
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AiResult(Base):
    """Journal of every AI (IntentEngine) call — ТЗ §4.12 invariant.

    Append-only: one row per call with the (truncated) input, the JSON
    output, the model/engine id, duration, confidence, an optional block
    reason (future guardrails) and the subsequent review outcome of the
    user/manager. Never deleted; corrections produce new rows or a review
    status update, the journal itself stays intact.
    """

    __tablename__ = "ai_results"
    __table_args__ = (Index("ix_ai_results_task_created", "task_type", "created_at"),)

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    task_type: Mapped[str] = mapped_column(String(40), nullable=False)
    user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    input_text: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    output_json: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    # Engine/model identifier ('keyword-ru-en-v1' for the deterministic
    # baseline; an LLM adapter will log its own model id after D-008 —
    # provider ids can be long, hence 120).
    model: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    duration_ms: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    blocked_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    review_status: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
