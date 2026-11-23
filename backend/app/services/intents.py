"""Intent fixation services (MVP-005): current user intents + review.

Business rules: INTENT_DETECTION.md. An intent is fixed ONLY by explicit
user choice (self-declaration via the bot) or by a manager marking (Web
Admin, later). AI suggestions are NEVER fixed on their own — the user
must confirm or correct them first (D-010 open: no qualification
triggers here; an intent is not a funnel stage).

``user_intents`` is the user's CURRENT state: fixing the same intent
again updates the existing row (source/confidence/created_at). The
proposal history lives in ``ai_results`` (append-only).
"""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audience import AiResult, Intent, UserIntent
from app.models.audience import AI_REVIEW_STATUSES, INTENT_SOURCES


class UnknownIntentError(Exception):
    """The given intent code is not in the five-intent reference."""


class InvalidIntentValueError(Exception):
    """A source/review value outside the allowed vocabularies."""


async def get_intent_or_none(session: AsyncSession, code: str) -> Optional[Intent]:
    return (
        await session.execute(select(Intent).where(Intent.code == code))
    ).scalar_one_or_none()


def intent_display_name(intent: Intent, locale: str) -> str:
    """Localized display name for bot messages (code as last resort)."""
    if locale == "ru":
        return intent.name_ru or intent.name_en or intent.code
    return intent.name_en or intent.name_ru or intent.code


async def list_intents(session: AsyncSession) -> list[Intent]:
    """The public reference (all five), stable order by code."""
    rows = await session.execute(select(Intent).order_by(Intent.code))
    return list(rows.scalars().all())


async def set_user_intent(
    session: AsyncSession,
    user_id: int,
    intent_code: str,
    source: str,
    confidence: Optional[float] = None,
    commit: bool = True,
) -> UserIntent:
    """Fix the user's intent (upsert of the current-state row).

    Re-fixing the same intent UPDATES the existing row in place: source,
    confidence and created_at reflect the latest fixation; the row id
    never changes. ``source`` must be 'bot' | 'admin' | 'ai'.

    ``confidence`` is only meaningful for source='ai' (proposal accepted
    as-is); bot/admin fixation is a fact and passes None. With
    ``commit=False`` the caller owns the transaction (used by bot flows
    that also update the ai_results review outcome atomically).
    """
    if source not in INTENT_SOURCES:
        raise InvalidIntentValueError(f"unknown intent source: {source!r}")
    intent = await get_intent_or_none(session, intent_code)
    if intent is None:
        raise UnknownIntentError(f"unknown intent code: {intent_code!r}")
    row = (
        await session.execute(
            select(UserIntent).where(
                UserIntent.user_id == user_id,
                UserIntent.intent_id == intent.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = UserIntent(user_id=user_id, intent_id=intent.id)
        session.add(row)
    row.source = source
    row.confidence = confidence
    row.created_at = datetime.now(timezone.utc)
    await session.flush()
    if commit:
        await session.commit()
    return row


async def list_user_intents(session: AsyncSession, user_id: int) -> list[UserIntent]:
    rows = await session.execute(
        select(UserIntent).where(UserIntent.user_id == user_id)
    )
    return list(rows.scalars().all())


async def set_ai_result_review(
    session: AsyncSession,
    ai_result_id: int,
    review_status: str,
    commit: bool = True,
) -> Optional[AiResult]:
    """Record the user's review outcome on a proposed ai_results row.

    'confirmed' — the user accepted the proposal; 'corrected' — the user
    picked a different intent instead; 'rejected' — explicit decline;
    'pending' — proposal shown, answer outstanding.
    """
    if review_status not in AI_REVIEW_STATUSES:
        raise InvalidIntentValueError(f"unknown review status: {review_status!r}")
    row = await session.get(AiResult, ai_result_id)
    if row is None:
        return None
    row.review_status = review_status
    if commit:
        await session.commit()
    return row
