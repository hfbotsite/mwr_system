"""Notification outbox endpoints (MVP-004).

The API only ENQUEUES (``pending`` rows); delivery happens in the
router-bot process (outbox poller — TELEGRAM_INTEGRATION.md).
``notifications:send`` is granted to owner / team_manager; row scoping is
``ensure_user_access`` (a team_manager may only notify users of his own
teams — server-side, AGENTS.md invariant 9).
"""

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, require_permission
from app.core.db import get_session
from app.models.operations import Notification
from app.schemas.operations import NotificationOut, NotificationSend
from app.services.access import ensure_user_access, get_user_or_404

router = APIRouter()


@router.post(
    "/notifications/send",
    response_model=NotificationOut,
    status_code=status.HTTP_201_CREATED,
)
async def enqueue_notification(
    payload: NotificationSend,
    principal: Principal = Depends(require_permission("notifications:send")),
    session: AsyncSession = Depends(get_session),
) -> Notification:
    await get_user_or_404(session, payload.user_id)
    await ensure_user_access(principal, session, payload.user_id)

    notification = Notification(user_id=payload.user_id, text=payload.text)
    session.add(notification)
    await session.commit()
    await session.refresh(notification)
    return notification


@router.get(
    "/users/{user_id}/notifications",
    response_model=list[NotificationOut],
)
async def list_user_notifications(
    user_id: int,
    principal: Principal = Depends(require_permission("notifications:send")),
    session: AsyncSession = Depends(get_session),
) -> list[Notification]:
    await get_user_or_404(session, user_id)
    await ensure_user_access(principal, session, user_id)

    stmt = (
        select(Notification)
        .where(Notification.user_id == user_id)
        .order_by(Notification.created_at, Notification.id)
    )
    return list((await session.execute(stmt)).scalars().all())
