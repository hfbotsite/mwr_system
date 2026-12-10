"""D-069 (owner, 09.12.2026): is the person really in the channel?

The bot is an administrator of the channel, so Telegram answers
``getChatMember`` for its members. A person who pressed «Изучить
подробности» is checked until Telegram confirms the subscription; only
then the lead becomes «Подписался на канал» (the press alone used to be
enough — D-068). The check runs in the background once a minute and at
once when the person returns to the bot.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.content import PublishingChannel
from app.models.identity import BotSurvey, TelegramAccount, User

logger = logging.getLogger(__name__)

CHECK_INTERVAL_SECONDS = 60.0
CHECK_BATCH = 50  # persons per run
CHECK_WINDOW_DAYS = 30  # after the press the person is checked for so long
# Telegram's answers that mean "is in the channel".
SUBSCRIBED_STATUSES = frozenset({"creator", "administrator", "member"})


async def public_channel_handle(
    session: AsyncSession, locale: str
) -> Optional[str]:
    """The language-matched active public channel; without one — any
    active public channel. Telegram answers membership questions about a
    channel by its @name."""
    channels = (
        await session.execute(
            select(PublishingChannel)
            .where(
                PublishingChannel.kind == "telegram",
                PublishingChannel.is_active.is_(True),
            )
            .order_by(PublishingChannel.id)
        )
    ).scalars().all()
    public = [c for c in channels if (c.chat_id or "").startswith("@")]
    chosen = [c for c in public if c.language == locale] or public
    return chosen[0].chat_id if chosen else None


async def pending_channel_checks(session: AsyncSession) -> list[int]:
    """Persons who pressed «Изучить подробности» and are not confirmed yet."""
    return list(
        (
            await session.execute(
                select(BotSurvey.user_id)
                .where(
                    BotSurvey.channel_opened_at.is_not(None),
                    BotSurvey.channel_subscribed_at.is_(None),
                    BotSurvey.channel_opened_at
                    >= datetime.now(timezone.utc) - timedelta(days=CHECK_WINDOW_DAYS),
                )
                .order_by(BotSurvey.channel_opened_at)
                .limit(CHECK_BATCH)
            )
        ).scalars().all()
    )


def is_member(chat_member) -> bool:
    """Telegram's answer → is the person in the channel?"""
    status = getattr(chat_member, "status", None)
    if status in SUBSCRIBED_STATUSES:
        return True
    # «restricted» with is_member=True is still a member (rare in channels).
    return status == "restricted" and bool(getattr(chat_member, "is_member", False))


async def verify_channel_subscription(bot, session_factory, user_id: int) -> Optional[bool]:
    """Ask Telegram whether the person is in the channel. Returns True /
    False, or None when the question could not be asked (no channel, no
    Telegram account, the person has not pressed the button yet)."""
    async with session_factory() as session:
        row = await session.scalar(
            select(BotSurvey).where(
                BotSurvey.user_id == user_id,
                BotSurvey.channel_opened_at.is_not(None),
                BotSurvey.channel_subscribed_at.is_(None),
            )
        )
        if row is None:
            return None
        account = await session.scalar(
            select(TelegramAccount)
            .where(TelegramAccount.user_id == user_id)
            .order_by(TelegramAccount.is_primary.desc(), TelegramAccount.id)
        )
        if account is None:
            return None
        locale = (await session.get(User, user_id)).locale
        handle = await public_channel_handle(session, locale)
        if handle is None:
            return None
    try:
        chat_member = await bot.get_chat_member(
            chat_id=handle, user_id=account.telegram_user_id
        )
    except Exception:  # noqa: BLE001 — Telegram's refusal must not break the bot
        logger.warning(
            "Could not ask Telegram about the channel membership of user %s", user_id
        )
        return None
    if not is_member(chat_member):
        return False
    async with session_factory() as session:
        fresh = await session.scalar(
            select(BotSurvey).where(BotSurvey.user_id == user_id)
        )
        if fresh is not None and fresh.channel_subscribed_at is None:
            fresh.channel_subscribed_at = datetime.now(timezone.utc)
            await session.commit()
    return True


async def check_pending_subscriptions(bot, session_factory) -> dict:
    """One run: every person waiting for confirmation is asked about.
    Returns how many were confirmed, are not in the channel yet, and
    could not be checked."""
    async with session_factory() as session:
        pending = await pending_channel_checks(session)
    counts = {"confirmed": 0, "not_yet": 0, "unknown": 0}
    for user_id in pending:
        try:
            result = await verify_channel_subscription(bot, session_factory, user_id)
        except Exception:  # noqa: BLE001 — one person must not stop the others
            logger.exception("Channel check failed for user %s", user_id)
            result = None
        counts["confirmed" if result else "not_yet" if result is False else "unknown"] += 1
    return counts


async def run_channel_subscription_checker(bot, session_factory) -> None:
    """Background loop of the bot (like the outbox poller)."""
    while True:
        try:
            counts = await check_pending_subscriptions(bot, session_factory)
            if counts["confirmed"] or counts["unknown"]:
                logger.info("Channel subscription check: %s", counts)
        except Exception:  # noqa: BLE001 — the loop must survive any failure
            logger.exception("Channel subscription check failed")
        await asyncio.sleep(CHECK_INTERVAL_SECONDS)
