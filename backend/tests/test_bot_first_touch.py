"""First-touch scenario (D-035 Этапы 1–3, owner's script): the very first
/start greets WITHOUT selling, offers the five interest buttons, records the
chosen intent (self-declaration) and recommends the language-matched
channel — subscription is optional. Repeat /start skips the scenario;
a share-link start keeps the D-015 touch/lead logic."""

import datetime as dt
from datetime import timezone

from aiogram.filters import CommandObject
from aiogram.types import Chat, Message
from aiogram.types import User as TgUser
from sqlalchemy import select

from app.bot import handlers
from app.bot.handlers import FirstTouch
from app.bot.texts import text
from app.models.audience import Intent, UserIntent
from app.models.content import PublishingChannel
from app.models.identity import TelegramAccount, User
from app.models.marketing import ShareLink, TouchEvent
from types import SimpleNamespace

from app.models.registration import Consultation

from test_bot_intents import make_bot_user


class FakeState:
    """Minimal FSMContext stand-in (MemoryStorage pattern in prod)."""

    def __init__(self) -> None:
        self.state = None
        self.data: dict = {}

    async def set_state(self, value) -> None:
        self.state = value

    async def update_data(self, **kwargs) -> None:
        self.data.update(kwargs)

    async def get_data(self) -> dict:
        return dict(self.data)


def _start_message(telegram_user_id: int, username: str, language_code: str):
    msg = Message(
        message_id=1,
        date=dt.datetime.now(timezone.utc),
        chat=Chat(id=telegram_user_id, type="private"),
        from_user=TgUser(
            id=telegram_user_id,
            is_bot=False,
            first_name="Ivan",
            username=username,
            language_code=language_code,
        ),
        text="/start",
    )
    return msg, CommandObject(args=None)


def _start_code_message(telegram_user_id: int, username: str, code: str):
    msg = Message(
        message_id=1,
        date=dt.datetime.now(timezone.utc),
        chat=Chat(id=telegram_user_id, type="private"),
        from_user=TgUser(
            id=telegram_user_id,
            is_bot=False,
            first_name="Ivan",
            username=username,
            language_code="ru",
        ),
        text=f"/start {code}",
    )
    return msg, CommandObject(args=code)


def _interest_message(telegram_user_id: int, body: str) -> Message:
    return Message(
        message_id=2,
        date=dt.datetime.now(timezone.utc),
        chat=Chat(id=telegram_user_id, type="private"),
        from_user=TgUser(id=telegram_user_id, is_bot=False, first_name="Ivan"),
        text=body,
    )


async def test_first_start_shows_greeting_and_five_interest_buttons(
    monkeypatch, session, session_factory
) -> None:
    tg_id = 920001
    msg, command = _start_message(tg_id, "first-touch-ru", "ru")
    state = FakeState()
    sent: list[tuple[str, dict]] = []

    async def fake_answer(self, body, **kwargs):
        sent.append((body, kwargs))

    monkeypatch.setattr(Message, "answer", fake_answer)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)

    await handlers.cmd_start(msg, command, state)

    assert state.state is FirstTouch.waiting_interest
    assert state.data.get("need_country") is True
    body, kwargs = sent[0]
    # The greeting follows the owner's script (no selling, no country wall).
    assert "Что тебе сейчас интереснее всего?" in body
    keyboard = kwargs["reply_markup"]
    labels = [btn.text for row in keyboard.keyboard for btn in row]
    assert labels == [
        "Хочу больше путешествовать",
        "Хочу узнать о MWR Life и Travel Advantage",
        "Интересует дополнительный доход",
        "Интересует партнёрский бизнес",
        "Хочу пообщаться лично",
    ]


async def test_interest_press_records_intent_and_recommends_channel(
    monkeypatch, session, session_factory
) -> None:
    tg_id = 920002
    user, _ = await make_bot_user(session, locale="en")
    session.add(
        PublishingChannel(
            code="wti_travel",
            kind="telegram",
            chat_id="@wti_travel",
            language="en",
            is_active=True,
        )
    )
    await session.commit()

    state = FakeState()
    state.state = FirstTouch.waiting_interest
    state.data["need_country"] = True
    sent: list[tuple[str, dict]] = []

    async def fake_answer(self, body, **kwargs):
        sent.append((body, kwargs))

    monkeypatch.setattr(Message, "answer", fake_answer)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)
    async def fake_resolve(telegram_user_id_):
        return SimpleNamespace(locale="en", id=user.id)

    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve)

    await handlers.on_first_touch_interest(
        _interest_message(tg_id, "I want to travel more"), state
    )

    intents = list(
        (
            await session.execute(
                select(UserIntent, Intent)
                .join(Intent, UserIntent.intent_id == Intent.id)
                .where(UserIntent.user_id == user.id)
            )
        ).all()
    )
    assert len(intents) == 1
    ui, intent = intents[0]
    assert intent.code == "travel_user"
    assert ui.source == "bot"

    rec_body, rec_kwargs = sent[0]
    assert "destination picks" in rec_body
    button = rec_kwargs["reply_markup"].inline_keyboard[0][0]
    assert button.url == "https://t.me/wti_travel"
    assert state.state is handlers.CountrySelection.waiting_country


async def test_business_interest_recommends_business_channel(
    monkeypatch, session, session_factory
) -> None:
    tg_id = 920003
    user, _ = await make_bot_user(session, locale="ru")

    state = FakeState()
    state.state = FirstTouch.waiting_interest
    state.data["need_country"] = True
    sent: list[str] = []

    async def fake_answer(self, body, **kwargs):
        sent.append(body)

    monkeypatch.setattr(Message, "answer", fake_answer)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)

    async def fake_resolve(telegram_user_id_):
        return SimpleNamespace(locale=user.locale, id=user.id)

    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve)

    await handlers.on_first_touch_interest(
        _interest_message(tg_id, "Интересует партнёрский бизнес"), state
    )

    intents = list(
        (
            await session.execute(
                select(UserIntent, Intent)
                .join(Intent, UserIntent.intent_id == Intent.id)
                .where(UserIntent.user_id == user.id)
            )
        ).all()
    )
    assert intents[0][1].code == "business_opportunity"
    assert any("партнёрской модели" in s for s in sent)


async def test_consultation_interest_records_consultation(
    monkeypatch, session, session_factory
) -> None:
    tg_id = 920004
    user, _ = await make_bot_user(session, locale="ru")

    state = FakeState()
    state.state = FirstTouch.waiting_interest
    state.data["need_country"] = True
    sent: list[str] = []

    async def fake_answer(self, body, **kwargs):
        sent.append(body)

    monkeypatch.setattr(Message, "answer", fake_answer)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)

    async def fake_resolve(telegram_user_id_):
        return SimpleNamespace(locale=user.locale, id=user.id)

    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve)

    await handlers.on_first_touch_interest(
        _interest_message(tg_id, "Хочу пообщаться лично"), state
    )

    intents = list(
        (
            await session.execute(
                select(UserIntent, Intent)
                .join(Intent, UserIntent.intent_id == Intent.id)
                .where(UserIntent.user_id == user.id)
            )
        ).all()
    )
    assert intents[0][1].code == "personal_consultation"
    consultations = list(
        (
            await session.execute(
                select(Consultation).where(Consultation.user_id == user.id)
            )
        ).scalars()
    )
    assert len(consultations) == 1


async def test_repeat_start_skips_first_touch(
    monkeypatch, session, session_factory
) -> None:
    tg_id = 920005
    msg, command = _start_message(tg_id, "repeat-touch", "ru")
    state = FakeState()
    sent: list[str] = []

    async def fake_answer(self, body, **kwargs):
        sent.append(body)

    monkeypatch.setattr(Message, "answer", fake_answer)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)

    await handlers.cmd_start(msg, command, state)
    assert state.state is FirstTouch.waiting_interest
    await handlers.on_first_touch_interest(
        _interest_message(tg_id, "Хочу больше путешествовать"), state
    )
    # Repeat /start: context restored, no re-qualification (invariant).
    msg2, command2 = _start_message(tg_id, "repeat-touch", "ru")
    state2 = FakeState()
    await handlers.cmd_start(msg2, command2, state2)
    assert state2.state is not FirstTouch.waiting_interest
    assert any("С возвращением!" in s for s in sent)


async def test_share_code_start_keeps_touch_and_first_touch(
    monkeypatch, session, session_factory
) -> None:
    owner_user = User(
        email="link-owner-ft@example.com",
        display_name="Link Owner",
        locale="ru",
        status="active",
    )
    session.add(owner_user)
    await session.flush()
    session.add(
        ShareLink(
            code="IGREELS001",
            source="instagram",
            referrer_type="user",
            referrer_user_id=owner_user.id,
            language="ru",
            is_active=True,
        )
    )
    await session.commit()

    tg_id = 920006
    msg, command = _start_code_message(tg_id, "link-touch", "IGREELS001")
    state = FakeState()
    sent: list[str] = []

    async def fake_answer(self, body, **kwargs):
        sent.append(body)

    monkeypatch.setattr(Message, "answer", fake_answer)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)

    await handlers.cmd_start(msg, command, state)

    account = (
        await session.execute(
            select(TelegramAccount).where(TelegramAccount.telegram_user_id == tg_id)
        )
    ).scalar_one_or_none()
    assert account is not None
    touches = list(
        (
            await session.execute(
                select(TouchEvent).where(TouchEvent.user_id == account.user_id)
            )
        ).scalars()
    )
    # The D-015 touch/lead logic is preserved AND the first-touch scenario
    # runs for the campaign user.
    assert len(touches) == 1
    assert state.state is FirstTouch.waiting_interest
    assert any("Что тебе сейчас интереснее всего?" in s for s in sent)


async def test_unknown_text_in_first_touch_falls_to_free_text(
    monkeypatch, session, session_factory
) -> None:
    tg_id = 920007
    user, _ = await make_bot_user(session, locale="ru")

    state = FakeState()
    state.state = FirstTouch.waiting_interest
    state.data["need_country"] = True
    sent: list[str] = []

    async def fake_answer(self, body, **kwargs):
        sent.append(body)

    monkeypatch.setattr(Message, "answer", fake_answer)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)

    async def fake_resolve(telegram_user_id_):
        return SimpleNamespace(locale=user.locale, id=user.id)

    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve)

    await handlers.on_first_touch_interest(
        _interest_message(tg_id, "абракадабра без смысла"), state
    )
    # The state is cleared; the free-text flow answered with the neutral
    # menu hint (IntentEngine found nothing → no intent fixed).
    assert state.state is None
    assert any("кнопки меню" in s for s in sent)
    intents = list(
        (
            await session.execute(
                select(UserIntent).where(UserIntent.user_id == user.id)
            )
        ).scalars()
    )
    assert intents == []


async def test_channel_recommendation_hides_button_without_public_handle(
    monkeypatch, session, session_factory
) -> None:
    """A channel with a numeric chat_id (no public @username) cannot be
    linked — the recommendation text is sent without a subscribe button."""
    session.add(
        PublishingChannel(
            code="tg_private",
            kind="telegram",
            chat_id="-1001234567890",
            language="ru",
            is_active=True,
        )
    )
    await session.commit()

    tg_id = 920008
    user, _ = await make_bot_user(session, locale="ru")

    state = FakeState()
    state.state = FirstTouch.waiting_interest
    state.data["need_country"] = True
    sent: list[tuple[str, dict]] = []

    async def fake_answer(self, body, **kwargs):
        sent.append((body, kwargs))

    monkeypatch.setattr(Message, "answer", fake_answer)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)

    async def fake_resolve(telegram_user_id_):
        return SimpleNamespace(locale=user.locale, id=user.id)

    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve)

    await handlers.on_first_touch_interest(
        _interest_message(tg_id, "Хочу больше путешествовать"), state
    )
    rec_body, rec_kwargs = sent[0]
    assert "подборками направлений" in rec_body
    assert rec_kwargs.get("reply_markup") is None
