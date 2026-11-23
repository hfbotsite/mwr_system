"""Intent endpoints (MVP-005).

``GET /intents`` — the public five-intent reference; readable by ANY
authorized principal (no permission required: the intent vocabulary is
not sensitive data, and the bot/Mini App need it without CRM roles).

``GET /users/{user_id}/intents`` — the user's CURRENT intents plus the
review state of their latest journaled intent-detection call: personal
CRM data, so ``funnel:read`` + row-level ``ensure_user_access`` apply
(analyst/viewer see the stage reference only — the same PII limitation
as funnel history). Writing intents through the API is NOT part of this
increment (Web Admin arrives later); the bot is a service principal and
writes via app.bot.services.
"""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal, require_permission
from app.core.db import get_session
from app.models.audience import AiResult, Intent, UserIntent
from app.schemas.audience import AiReviewOut, IntentOut, UserIntentOut, UserIntentsOut
from app.services.access import ensure_user_access, get_user_or_404
from app.services.intents import list_intents

router = APIRouter()


@router.get("/intents", response_model=list[IntentOut])
async def list_public_intents(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> list[Intent]:
    """Reference of the five product intents (BUSINESS_REQUIREMENTS §1)."""
    return await list_intents(session)


@router.get("/users/{user_id}/intents", response_model=UserIntentsOut)
async def get_user_intents(
    user_id: int,
    principal: Principal = Depends(require_permission("funnel:read")),
    session: AsyncSession = Depends(get_session),
) -> UserIntentsOut:
    await get_user_or_404(session, user_id)
    await ensure_user_access(principal, session, user_id)

    rows = await session.execute(
        select(UserIntent, Intent)
        .join(Intent, Intent.id == UserIntent.intent_id)
        .where(UserIntent.user_id == user_id)
        .order_by(UserIntent.created_at, UserIntent.id)
    )
    items = [
        UserIntentOut(
            intent_code=intent.code,
            name_en=intent.name_en,
            name_ru=intent.name_ru,
            source=row.source,
            confidence=row.confidence,
            created_at=row.created_at,
        )
        for row, intent in rows.all()
    ]
    last_review = (
        await session.execute(
            select(AiResult)
            .where(
                AiResult.user_id == user_id,
                AiResult.task_type == "intent_detection",
            )
            .order_by(AiResult.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return UserIntentsOut(
        user_id=user_id,
        items=items,
        last_ai_review=AiReviewOut.model_validate(last_review)
        if last_review is not None
        else None,
    )
