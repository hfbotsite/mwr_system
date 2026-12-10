"""D-069 (owner, 09.12.2026): «Подписался на канал» only after Telegram confirmed it."""

from types import SimpleNamespace

from sqlalchemy import select

from app.bot import channel_check
from app.models.content import PublishingChannel
from app.models.identity import BotSurvey
from app.models.crm import Lead
from test_bot_intents import make_bot_user


class FakeTelegram:
    """Answers of Telegram to getChatMember: {telegram_user_id: status}."""

    def __init__(self, statuses: dict) -> None:
        self.statuses = statuses
        self.calls: list = []

    async def get_chat_member(self, chat_id, user_id):
        self.calls.append((chat_id, user_id))
        if user_id not in self.statuses:
            raise RuntimeError("bot is not an administrator of the channel")
        return SimpleNamespace(status=self.statuses[user_id], is_member=False)


async def _channel(session) -> None:
    session.add(
        PublishingChannel(
            code="telegram_d069", chat_id="@d069channel",
            language="ru", kind="telegram", is_active=True,
        )
    )
    await session.commit()


async def _pressed(session, user_id: int) -> None:
    session.add(BotSurvey(user_id=user_id, step="value", answers={}))
    await session.commit()


async def _mark_pressed(session, user_id: int) -> None:
    from datetime import datetime, timezone

    row = await session.scalar(select(BotSurvey).where(BotSurvey.user_id == user_id))
    row.channel_opened_at = datetime.now(timezone.utc)
    await session.commit()


async def test_membership_is_read_from_telegram(session, session_factory) -> None:
    assert channel_check.is_member(SimpleNamespace(status="member", is_member=False))
    assert channel_check.is_member(SimpleNamespace(status="administrator", is_member=False))
    assert channel_check.is_member(SimpleNamespace(status="creator", is_member=False))
    assert channel_check.is_member(SimpleNamespace(status="restricted", is_member=True))
    assert not channel_check.is_member(SimpleNamespace(status="left", is_member=False))
    assert not channel_check.is_member(SimpleNamespace(status="kicked", is_member=False))


async def test_subscription_is_confirmed_only_when_telegram_says_so(
    session, session_factory
) -> None:
    await _channel(session)
    member, member_tg = await make_bot_user(session)
    await _pressed(session, member.id)
    await _mark_pressed(session, member.id)
    outsider, outsider_tg = await make_bot_user(session)
    await _pressed(session, outsider.id)
    await _mark_pressed(session, outsider.id)

    telegram = FakeTelegram({member_tg: "member", outsider_tg: "left"})
    # One background run: the member is confirmed, the other one is not.
    counts = await channel_check.check_pending_subscriptions(telegram, session_factory)
    assert counts == {"confirmed": 1, "not_yet": 1, "unknown": 0}
    async with session_factory() as check:
        confirmed = await check.scalar(
            select(BotSurvey).where(BotSurvey.user_id == member.id)
        )
        waiting = await check.scalar(
            select(BotSurvey).where(BotSurvey.user_id == outsider.id)
        )
        assert confirmed.channel_subscribed_at is not None
        assert waiting.channel_subscribed_at is None
    # The confirmed person is no longer asked about.
    telegram.calls.clear()
    await channel_check.check_pending_subscriptions(telegram, session_factory)
    assert [call[1] for call in telegram.calls] == [outsider_tg]

    # The outsider joins later: the next run confirms them.
    telegram.statuses[outsider_tg] = "member"
    await channel_check.check_pending_subscriptions(telegram, session_factory)
    async with session_factory() as check:
        joined = await check.scalar(
            select(BotSurvey).where(BotSurvey.user_id == outsider.id)
        )
        assert joined.channel_subscribed_at is not None


async def test_telegram_refusal_does_not_break_the_bot(session, session_factory) -> None:
    await _channel(session)
    user, tg_id = await make_bot_user(session)
    await _pressed(session, user.id)
    await _mark_pressed(session, user.id)
    telegram = FakeTelegram({})  # the bot lost its admin rights
    counts = await channel_check.check_pending_subscriptions(telegram, session_factory)
    assert counts == {"confirmed": 0, "not_yet": 0, "unknown": 1}
    async with session_factory() as check:
        row = await check.scalar(select(BotSurvey).where(BotSurvey.user_id == user.id))
        assert row.channel_subscribed_at is None
    # Nobody pressed the button — nobody is asked.
    fresh, _ = await make_bot_user(session)
    assert await channel_check.verify_channel_subscription(
        telegram, session_factory, fresh.id
    ) is None
