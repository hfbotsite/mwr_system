"""Bot intent flow tests (MVP-005): menu-button self-declaration, the
free-text fallback (proposal / neutral hint) and the review outcomes.

Service-level tests run without Telegram; handler-level tests follow the
existing test_bot_handlers.py pattern (aiogram patched, real DB via the
session factory)."""

from datetime import datetime, timezone
from itertools import count
from types import SimpleNamespace

from aiogram.types import Chat, Message
from aiogram.types import User as TgUser
from sqlalchemy import func, select

from app.bot import handlers, services
from app.bot.texts import text
from app.models.audience import AiResult, UserIntent
from app.models.identity import TelegramAccount, User

_tg_counter = count(200000001)
_email_counter = count(500)


async def make_bot_user(session, locale: str = "ru") -> tuple[User, int]:
    """A platform user with a primary Telegram account; returns (user, tg_id)."""
    user = User(
        email=f"bot-intent-{next(_email_counter)}@example.com",
        display_name="Bot User",
        locale=locale,
        status="active",
    )
    session.add(user)
    await session.flush()
    telegram_user_id = next(_tg_counter)
    session.add(
        TelegramAccount(
            user_id=user.id,
            telegram_user_id=telegram_user_id,
            username="tguser",
            first_name="Ivan",
            is_primary=True,
        )
    )
    await session.commit()
    return user, telegram_user_id


async def user_intent_rows(session, user_id: int) -> list[UserIntent]:
    return list(
        (
            await session.execute(
                select(UserIntent).where(UserIntent.user_id == user_id)
            )
        )
        .scalars()
        .all()
    )


async def ai_result_rows(session, user_id: int) -> list[AiResult]:
    return list(
        (
            await session.execute(
                select(AiResult).where(AiResult.user_id == user_id)
            )
        )
        .scalars()
        .all()
    )


class FakeState:
    """Minimal FSMContext stand-in (MemoryStorage pattern in prod)."""

    def __init__(self) -> None:
        self.state = None
        self.data: dict = {}

    async def set_state(self, value) -> None:
        self.state = value

    async def update_data(self, **kwargs) -> None:
        self.data.update(kwargs)


def make_message(telegram_user_id: int, body: str) -> Message:
    return Message(
        message_id=1,
        date=datetime.now(timezone.utc),
        chat=Chat(id=telegram_user_id, type="private"),
        from_user=TgUser(id=telegram_user_id, is_bot=False, first_name="Ivan"),
        text=body,
    )


# --- menu buttons: self-declaration ------------------------------------------


async def test_menu_travel_button_fixes_intent(
    monkeypatch, session, session_factory
) -> None:
    user, tg_id = await make_bot_user(session)
    sent: list[str] = []

    async def fake_answer(self, body, **kwargs):
        sent.append(body)

    async def fake_resolve(telegram_user_id_):
        return SimpleNamespace(locale="ru", id=user.id)

    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)
    monkeypatch.setattr(Message, "answer", fake_answer)

    await handlers.on_menu_action(
        make_message(tg_id, "Путешествия"), SimpleNamespace()
    )

    assert sent == [text("ru", "travel")]  # placeholder text unchanged
    rows = await user_intent_rows(session, user.id)
    assert len(rows) == 1
    assert rows[0].source == "bot"


async def test_menu_membership_and_income_buttons(
    monkeypatch, session, session_factory
) -> None:
    user, tg_id = await make_bot_user(session)
    codes = []

    async def fake_resolve(telegram_user_id_):
        return SimpleNamespace(locale="en", id=user.id)

    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)
    async def fake_answer(self, body, **kwargs):
        pass

    monkeypatch.setattr(Message, "answer", fake_answer)

    async def fake_record(session_, user_id_, intent_code):
        codes.append(intent_code)

    monkeypatch.setattr(services, "record_menu_intent", fake_record)
    await handlers.on_menu_action(
        make_message(tg_id, "Membership"), SimpleNamespace()
    )
    await handlers.on_menu_action(make_message(tg_id, "Доход"), SimpleNamespace())
    assert codes == ["club_membership", "passive_income"]


async def test_consultation_button_fixes_consultation_intent(
    monkeypatch, session, session_factory
) -> None:
    from app.models.operations import Notification
    from app.models.registration import Consultation

    user, tg_id = await make_bot_user(session)
    sent: list[str] = []

    async def fake_answer(self, body, **kwargs):
        sent.append(body)

    async def fake_resolve(telegram_user_id_):
        return SimpleNamespace(locale="ru", id=user.id)

    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)
    monkeypatch.setattr(Message, "answer", fake_answer)

    await handlers.on_menu_action(
        make_message(tg_id, "Консультация"), SimpleNamespace()
    )

    assert sent == [text("ru", "consultation_requested")]
    consultations = (
        await session.execute(
            select(func.count()).select_from(Consultation).where(
                Consultation.user_id == user.id
            )
        )
    ).scalar_one()
    assert consultations == 1  # append-only fact preserved
    assert (
        await session.execute(
            select(func.count()).select_from(Notification)
        )
    ).scalar_one() == 1
    rows = await user_intent_rows(session, user.id)
    assert len(rows) == 1
    assert rows[0].source == "bot"  # personal_consultation


# --- free-text fallback -------------------------------------------------------


async def test_free_text_confident_proposes(monkeypatch, session, session_factory):
    user, tg_id = await make_bot_user(session)
    sent: list[tuple[str, dict]] = []

    async def fake_answer(self, body, **kwargs):
        sent.append((body, kwargs))

    async def fake_resolve(telegram_user_id_):
        return SimpleNamespace(locale="ru", id=user.id)

    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)
    monkeypatch.setattr(Message, "answer", fake_answer)

    state = FakeState()
    await handlers.on_free_text(
        make_message(tg_id, "хочу путешествовать дёшево"), state
    )

    assert len(sent) == 1
    proposal_text, kwargs = sent[0]
    assert proposal_text == text("ru", "intent_proposal", intent="Путешествия")
    keyboard = kwargs["reply_markup"]
    buttons = [btn for row in keyboard.inline_keyboard for btn in row]
    assert [btn.text for btn in buttons] == [
        text("ru", "intent_proposal_yes"),
        text("ru", "intent_proposal_manual"),
    ]
    confirm = buttons[0].callback_data
    manual = buttons[1].callback_data
    assert confirm.startswith("intent:confirm:")
    assert manual.startswith("intent:manual:")

    # Journaled + pending; NOTHING fixed yet.
    results = await ai_result_rows(session, user.id)
    assert len(results) == 1
    assert results[0].model == "keyword-ru-en-v1"
    assert results[0].review_status == "pending"
    assert await user_intent_rows(session, user.id) == []
    assert state.state == handlers.IntentProposal.waiting_confirmation
    assert state.data["intent_proposal"] == "travel_user"
    assert state.data["ai_result_id"] == results[0].id

    # The user presses «Да» → source='bot' + review 'confirmed'.
    await services.confirm_proposed_intent(
        session, user.id, "travel_user", results[0].id
    )
    rows = await user_intent_rows(session, user.id)
    assert len(rows) == 1 and rows[0].source == "bot"
    assert (await ai_result_rows(session, user.id))[0].review_status == "confirmed"


async def test_free_text_low_confidence_hint_only(
    monkeypatch, session, session_factory
):
    """«заработок» alone (confidence 1/3 < 0.5): journaled, NO proposal,
    NO intent fixed — a neutral menu hint instead."""
    user, tg_id = await make_bot_user(session)
    sent: list[tuple[str, dict]] = []

    async def fake_answer(self, body, **kwargs):
        sent.append((body, kwargs))

    async def fake_resolve(telegram_user_id_):
        return SimpleNamespace(locale="ru", id=user.id)

    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)
    monkeypatch.setattr(Message, "answer", fake_answer)

    state = FakeState()
    await handlers.on_free_text(make_message(tg_id, "заработок"), state)

    assert len(sent) == 1
    hint_text, kwargs = sent[0]
    assert hint_text == text("ru", "free_text_hint")
    assert "reply_markup" in kwargs  # the menu keyboard comes back
    assert state.state is None  # no pending proposal

    results = await ai_result_rows(session, user.id)
    assert len(results) == 1  # the call IS journaled (ТЗ §4.12)
    assert results[0].review_status is None
    assert await user_intent_rows(session, user.id) == []


async def test_free_text_unknown_user_silently_ignored(
    monkeypatch, session, session_factory
):
    sent: list[str] = []

    async def fake_answer(self, body, **kwargs):
        sent.append(body)

    async def fake_resolve_none(telegram_user_id_):
        return None

    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve_none)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)
    monkeypatch.setattr(Message, "answer", fake_answer)

    await handlers.on_free_text(
        make_message(999000111, "хочу путешествовать дёшево"), FakeState()
    )
    assert sent == []
    assert (await session.execute(select(func.count()).select_from(AiResult))).scalar_one() == 0


# --- manual choice / review outcomes -----------------------------------------


async def test_manual_choice_same_as_proposal_confirms(session) -> None:
    user, _ = await make_bot_user(session)
    classification = await services.classify_message(
        session, user_id=user.id, message_text="хочу путешествовать дёшево",
        language="ru",
    )
    await services.choose_intent_manually(
        session, user.id, classification.intent_code,
        ai_result_id=classification.ai_result_id,
        proposed_code=classification.intent_code,
    )
    assert (await ai_result_rows(session, user.id))[0].review_status == "confirmed"
    rows = await user_intent_rows(session, user.id)
    assert len(rows) == 1 and rows[0].source == "bot"


async def test_manual_choice_other_intent_corrects(session) -> None:
    user, _ = await make_bot_user(session)
    classification = await services.classify_message(
        session, user_id=user.id, message_text="хочу путешествовать дёшево",
        language="ru",
    )
    await services.choose_intent_manually(
        session, user.id, "club_membership",
        ai_result_id=classification.ai_result_id,
        proposed_code=classification.intent_code,
    )
    assert (await ai_result_rows(session, user.id))[0].review_status == "corrected"
    rows = await user_intent_rows(session, user.id)
    assert [row.source for row in rows] == ["bot"]  # still the user's choice


def test_parse_intent_callback() -> None:
    assert handlers.parse_intent_callback("intent:confirm:42:travel_user", "confirm") == (
        42,
        "travel_user",
        None,
    )
    assert handlers.parse_intent_callback(
        "intent:pick:7:club_membership:travel_user", "pick"
    ) == (7, "club_membership", "travel_user")
    assert handlers.parse_intent_callback(
        "intent:pick:7:club_membership:none", "pick"
    ) == (7, "club_membership", None)
    assert handlers.parse_intent_callback("intent:confirm:abc:x", "confirm") is None
    assert handlers.parse_intent_callback("intent:confirm:1:x", "pick") is None
    assert handlers.parse_intent_callback("other:confirm:1:x", "confirm") is None
