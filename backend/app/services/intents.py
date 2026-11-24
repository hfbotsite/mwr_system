"""Intent fixation services (MVP-005): current user intents + review.

Business rules: INTENT_DETECTION.md. An intent is fixed ONLY by explicit
user choice (self-declaration via the bot) or by a manager marking (Web
Admin, later). AI suggestions are NEVER fixed on their own — the user
must confirm or correct them first (D-010 open: no qualification
triggers here; an intent is not a funnel stage).

``user_intents`` is the user's CURRENT state: fixing the same intent
again updates the existing row (source/confidence/created_at). The
proposal history lives in ``ai_results`` (append-only).

Review updates (``set_ai_result_review``) are bound to the owning user
and a still-'pending' intent_detection row, and the proposal itself is
re-read from ``ai_results.output_json`` on the server: Telegram
callback_data is user-controlled input and never trusted (review
MVP-005a).
"""

import json
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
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


async def _find_user_intent(
    session: AsyncSession, user_id: int, intent_id: int
) -> Optional[UserIntent]:
    return (
        await session.execute(
            select(UserIntent).where(
                UserIntent.user_id == user_id,
                UserIntent.intent_id == intent_id,
            )
        )
    ).scalar_one_or_none()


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
    never changes. ``source`` must be 'bot' | 'admin' | 'ai' | 'mini_app'
    (MVP-006: an explicit choice inside the Mini App is a self-declaration
    like a bot menu press).

    ``confidence`` is only meaningful for source='ai' (proposal accepted
    as-is); bot/admin fixation is a fact and passes None. A non-None
    confidence MUST lie within [0.0, 1.0] — anything outside raises
    (same validation style as the vocabulary checks above; the caller's
    data is never silently altered).

    With ``commit=False`` the caller owns the transaction (used by bot
    flows that also update the ai_results review outcome atomically).

    Race safety (same pattern as bot ``handle_start``): two concurrent
    fixations of the same (user_id, intent_id) pair both miss the lookup
    and try to INSERT; the loser hits IntegrityError on
    ``uq_user_intents_pair``, rolls back, re-reads the winner's row and
    updates it in place — the caller gets the existing row (stable id),
    no error and no duplicate.
    """
    if source not in INTENT_SOURCES:
        raise InvalidIntentValueError(f"unknown intent source: {source!r}")
    if source == "ai" and confidence is not None and not (0.0 <= confidence <= 1.0):
        raise InvalidIntentValueError(
            f"confidence out of range for source='ai': {confidence!r}"
        )
    intent = await get_intent_or_none(session, intent_code)
    if intent is None:
        raise UnknownIntentError(f"unknown intent code: {intent_code!r}")
    intent_id = intent.id

    def _apply(target: UserIntent) -> None:
        target.source = source
        target.confidence = confidence
        target.created_at = datetime.now(timezone.utc)

    row = await _find_user_intent(session, user_id, intent_id)
    if row is not None:
        _apply(row)
        await session.flush()
        if commit:
            await session.commit()
        return row

    row = UserIntent(user_id=user_id, intent_id=intent_id)
    _apply(row)
    session.add(row)
    try:
        await session.flush()
    except IntegrityError:
        # Lost an insert race: a concurrent transaction fixed the same
        # pair between our lookup and our flush. Roll back the failed
        # INSERT and update the winner's row in place (same upsert
        # contract: stable id, no duplicates, no error out).
        await session.rollback()
        row = await _find_user_intent(session, user_id, intent_id)
        if row is None:  # pragma: no cover — pair exists by uniqueness
            raise
        _apply(row)
        await session.flush()
    if commit:
        await session.commit()
    return row


async def list_user_intents(session: AsyncSession, user_id: int) -> list[UserIntent]:
    rows = await session.execute(
        select(UserIntent).where(UserIntent.user_id == user_id)
    )
    return list(rows.scalars().all())


async def get_reviewable_ai_result(
    session: AsyncSession, ai_result_id: int, user_id: int
) -> Optional[AiResult]:
    """The ai_results row ``user_id`` may review right now, else None.

    All checks are SERVER-side (review MVP-005a): callback_data is
    user-controlled and never trusted. The row must exist, belong to
    this user, be an intent_detection result and still be 'pending'
    (each proposal is answered once; a repeated/stale button press is
    refused silently).
    """
    row = await session.get(AiResult, ai_result_id)
    if row is None:
        return None
    if row.user_id != user_id:
        return None
    if row.task_type != "intent_detection":
        return None
    if row.review_status != "pending":
        return None
    return row


def proposed_intent_code_from_output(output_json: Optional[str]) -> Optional[str]:
    """Parse the journaled proposal intent from ai_results.output_json.

    Server-side source of truth for "what was proposed to this user" —
    the ``proposed`` part of callback_data is never compared instead
    (a forged code must not turn a correction into a confirmation).
    Unparsable/missing output → None.
    """
    if not output_json:
        return None
    try:
        payload = json.loads(output_json)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    intent = payload.get("intent")
    return intent if isinstance(intent, str) else None


async def set_ai_result_review(
    session: AsyncSession,
    ai_result_id: int,
    review_status: str,
    *,
    user_id: int,
    commit: bool = True,
) -> Optional[AiResult]:
    """Record the user's review outcome on a proposed ai_results row.

    'confirmed' — the user accepted the proposal; 'corrected' — the user
    picked a different intent instead; 'rejected' — explicit decline;
    'pending' — proposal shown, answer outstanding.

    The row must pass ``get_reviewable_ai_result`` (exists, belongs to
    ``user_id``, task_type 'intent_detection', status 'pending') — any
    other case is a SILENT refusal returning None (a forged or stale
    answer never changes somebody else's journal row; the caller keeps
    the outcome and decides on its own reply).
    """
    if review_status not in AI_REVIEW_STATUSES:
        raise InvalidIntentValueError(f"unknown review status: {review_status!r}")
    row = await get_reviewable_ai_result(session, ai_result_id, user_id)
    if row is None:
        return None
    row.review_status = review_status
    if commit:
        await session.commit()
    return row
