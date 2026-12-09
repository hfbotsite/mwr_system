"""Router-bot service tests (MVP-004) — pure DB level, no Telegram.

Covers the /start registration flow (find-or-create user, D-015a lead
routing, touch events), country/language management, consultation
requests and the notification outbox processor.
"""

from itertools import count

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.bot import services
from app.bot.services import CountrySelectionError, handle_start
from app.bot.texts import text
from app.models.crm import Lead
from app.models.geo import Country
from app.models.identity import Role, TelegramAccount, User, UserRole
from app.models.marketing import ShareLink, TouchEvent
from app.models.operations import Notification

_tg_counter = count(100000001)
_email_counter = count(1)


async def make_referrer(session, role_code="partner") -> User:
    """A platform user with the given role (for referrer_type='partner')."""
    user = User(
        email=f"bot-referrer-{next(_email_counter)}@example.com",
        display_name="Referrer",
        locale="ru",
        status="active",
    )
    session.add(user)
    await session.flush()
    role = (
        await session.execute(select(Role).where(Role.code == role_code))
    ).scalar_one()
    session.add(UserRole(user_id=user.id, role_id=role.id))
    await session.commit()
    return user


async def make_link(session, **overrides) -> ShareLink:
    defaults = {
        "code": f"testcode{next(_email_counter):04d}",
        "source": "instagram",
        "campaign": "spring",
        "referrer_type": "system",
        "is_active": True,
    }
    defaults.update(overrides)
    link = ShareLink(**defaults)
    session.add(link)
    await session.commit()
    return link


async def start(session, payload_code=None, language_code="ru", **kwargs):
    return await handle_start(
        session,
        telegram_user_id=kwargs.pop("telegram_user_id", next(_tg_counter)),
        username=kwargs.pop("username", "tguser"),
        first_name=kwargs.pop("first_name", "Ivan"),
        last_name=kwargs.pop("last_name", None),
        language_code=language_code,
        payload_code=payload_code,
    )


async def touch_count(session, telegram_user_id: int) -> int:
    return await session.scalar(
        select(func.count())
        .select_from(TouchEvent)
        .where(TouchEvent.telegram_user_id == telegram_user_id)
    )


async def lead_count(session, user_id: int) -> int:
    return await session.scalar(
        select(func.count()).select_from(Lead).where(Lead.user_id == user_id)
    )


async def account_tg_id(session, user_id: int) -> int:
    """The user's telegram id read from the DB (no lazy relationship access)."""
    return (
        await session.execute(
            select(TelegramAccount.telegram_user_id).where(
                TelegramAccount.user_id == user_id
            )
        )
    ).scalar_one()


# --- /start: registration & context restoration -----------------------------


async def test_start_new_user_without_payload(session) -> None:
    result = await start(session, language_code="ru")
    assert result.is_new is True
    assert result.lead_created is False
    assert result.share_link is None
    assert result.need_country_selection is True
    assert result.language == "ru"
    user = result.user
    assert user.email is None and user.password_hash is None
    tg_id = await account_tg_id(session, user.id)
    account = (
        await session.execute(
            select(TelegramAccount).where(TelegramAccount.user_id == user.id)
        )
    ).scalar_one()
    assert account.username == "tguser"
    assert account.first_name == "Ivan"
    assert account.language_code == "ru"
    assert await touch_count(session, tg_id) == 0
    assert await lead_count(session, user.id) == 0


async def test_start_locale_rules(session) -> None:
    en = await start(session, language_code="en-US")
    assert en.language == "en"
    de = await start(session, language_code="de")
    assert de.language == "en"  # non-ru → en


async def test_start_again_restores_context(session) -> None:
    """Repeated /start returns the SAME user — no duplicate registration."""
    tg_id = next(_tg_counter)
    first = await handle_start(session, telegram_user_id=tg_id, language_code="ru")
    second = await handle_start(
        session, telegram_user_id=tg_id, username="tguser", language_code="en"
    )
    assert second.is_new is False
    assert second.user.id == first.user.id
    # one person — one primary record: exactly one telegram account
    accounts = await session.scalar(
        select(func.count())
        .select_from(TelegramAccount)
        .where(TelegramAccount.telegram_user_id == tg_id)
    )
    assert accounts == 1


# --- /start with share-link payload: touch + lead routing (D-015a) ----------


async def test_partner_link_creates_personal_lead_and_touch(session) -> None:
    partner = await make_referrer(session, role_code="partner")
    link = await make_link(
        session,
        referrer_type="partner",
        referrer_user_id=partner.id,
        language="en",
        post="post_7",
        creative="c1",
    )
    tg_id = next(_tg_counter)
    result = await handle_start(
        session,
        telegram_user_id=tg_id,
        username="newcomer",
        first_name="Ann",
        language_code="ru",
        payload_code=link.code,
    )
    assert result.is_new is True
    assert result.lead_created is True
    assert result.share_link.id == link.id
    # language comes from the share link, not the telegram locale
    assert result.language == "en"
    lead = (
        await session.execute(select(Lead).where(Lead.user_id == result.user.id))
    ).scalar_one()
    assert lead.type == "personal"
    assert lead.assigned_user_id == partner.id
    assert lead.assigned_at is not None
    assert lead.created_by is None  # trusted service principal
    touch = (
        await session.execute(
            select(TouchEvent).where(TouchEvent.telegram_user_id == tg_id)
        )
    ).scalar_one()
    assert touch.share_link_id == link.id
    assert touch.user_id == result.user.id
    assert touch.raw_payload == link.code
    assert touch.source == "instagram"
    assert touch.campaign == "spring"
    assert touch.creative == "c1"
    assert touch.language == "en"
    assert touch.post == "post_7"
    assert touch.referrer_type == "partner"
    assert touch.referrer_user_id == partner.id


async def test_user_link_creates_central_lead(session) -> None:
    referrer = await make_referrer(session, role_code="partner")
    link = await make_link(
        session, referrer_type="user", referrer_user_id=referrer.id
    )
    tg_id = next(_tg_counter)
    result = await handle_start(
        session, telegram_user_id=tg_id, language_code="ru", payload_code=link.code
    )
    assert result.lead_created is True
    lead = (
        await session.execute(select(Lead).where(Lead.user_id == result.user.id))
    ).scalar_one()
    # D-015a: a plain user's share routes the lead to the Central pool;
    # the referrer is preserved in the touch event as a fact.
    assert lead.type == "central"
    assert lead.assigned_user_id is None
    touch = (
        await session.execute(
            select(TouchEvent).where(TouchEvent.telegram_user_id == tg_id)
        )
    ).scalar_one()
    assert touch.referrer_type == "user"
    assert touch.referrer_user_id == referrer.id


async def test_system_link_creates_central_lead(session) -> None:
    link = await make_link(session, referrer_type="system")
    result = await start(session, payload_code=link.code)
    lead = (
        await session.execute(select(Lead).where(Lead.user_id == result.user.id))
    ).scalar_one()
    assert lead.type == "central"
    assert lead.assigned_user_id is None


async def test_existing_user_gets_touch_but_no_new_lead(session) -> None:
    """A later link fixes the touch; it never duplicates leads."""
    tg_id = next(_tg_counter)
    first = await handle_start(session, telegram_user_id=tg_id, language_code="ru")
    partner = await make_referrer(session)
    link = await make_link(
        session, referrer_type="partner", referrer_user_id=partner.id
    )
    second = await handle_start(
        session, telegram_user_id=tg_id, language_code="ru", payload_code=link.code
    )
    assert second.is_new is False
    assert second.user.id == first.user.id
    assert second.lead_created is False
    assert await touch_count(session, tg_id) == 1
    assert await lead_count(session, first.user.id) == 0


async def test_inactive_link_treated_as_direct(session) -> None:
    partner = await make_referrer(session)
    link = await make_link(
        session, referrer_type="partner", referrer_user_id=partner.id, is_active=False
    )
    result = await start(session, payload_code=link.code)
    assert result.share_link is None
    assert result.lead_created is False
    assert await touch_count(session, await account_tg_id(session, result.user.id)) == 0


async def test_unknown_payload_treated_as_direct(session) -> None:
    """The bot does not scold a user for a stale/wrong code."""
    result = await start(session, payload_code="doesnotexist")
    assert result.is_new is True
    assert result.share_link is None
    assert result.lead_created is False
    assert await touch_count(session, await account_tg_id(session, result.user.id)) == 0


async def test_start_link_language_falls_back_when_unsupported(session) -> None:
    """A link language outside {ru,en} (e.g. a row written directly to the
    DB) falls back to the Telegram locale (review MVP-004a)."""
    link_xx = await make_link(session, language="xx")
    result = await start(session, payload_code=link_xx.code, language_code="ru")
    assert result.language == "ru"  # telegram fallback, not 'xx'

    link_de = await make_link(session, language="de")
    result_en = await start(session, payload_code=link_de.code, language_code=None)
    assert result_en.language == "en"


async def test_start_race_returns_user_created_in_parallel(
    session, session_factory, monkeypatch
) -> None:
    """IntegrityError on create (unique telegram_user_id) → rollback and
    exactly ONE retry, which must return the user the parallel transaction
    created (review MVP-004a)."""
    tg_id = next(_tg_counter)
    calls = {"n": 0}
    created_ids: list[int] = []
    original = services._handle_start_once

    async def racing(session, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            # The parallel transaction wins: creates user + telegram account.
            async with session_factory() as other:
                winner = User(
                    email=f"race-{tg_id}@example.com",
                    display_name="Winner",
                    locale="ru",
                    status="active",
                )
                other.add(winner)
                await other.flush()
                other.add(
                    TelegramAccount(
                        user_id=winner.id, telegram_user_id=tg_id, is_primary=True
                    )
                )
                await other.commit()
                created_ids.append(winner.id)
            await session.rollback()
            raise IntegrityError(
                "INSERT INTO telegram_accounts ...", {}, Exception("UNIQUE")
            )
        return await original(session, **kwargs)

    monkeypatch.setattr(services, "_handle_start_once", racing)
    result = await handle_start(
        session, telegram_user_id=tg_id, language_code="ru", username="loser"
    )

    assert calls["n"] == 2  # exactly one retry, no loop
    assert created_ids == [result.user.id]
    assert result.is_new is False
    assert result.lead_created is False
    accounts = await session.scalar(
        select(func.count())
        .select_from(TelegramAccount)
        .where(TelegramAccount.telegram_user_id == tg_id)
    )
    assert accounts == 1


# --- country / language management (D-004) -----------------------------------


async def test_set_country_valid(session) -> None:
    result = await start(session)
    country = await services.set_country(session, result.user.id, " ru ")
    assert country.code == "RU"
    user = await session.get(User, result.user.id)
    assert user.country_code == "RU"


async def test_set_country_disabled_refused(session) -> None:
    result = await start(session)
    th = (
        await session.execute(select(Country).where(Country.code == "TH"))
    ).scalar_one()
    th.promotion_status = "disabled"  # owner switched the market off
    await session.commit()
    with pytest.raises(CountrySelectionError) as exc:
        await services.set_country(session, result.user.id, "TH")
    assert exc.value.reason == "disabled"
    user = await session.get(User, result.user.id)
    assert user.country_code is None


async def test_set_country_unknown_refused(session) -> None:
    result = await start(session)
    with pytest.raises(CountrySelectionError) as exc:
        await services.set_country(session, result.user.id, "ZZ")
    assert exc.value.reason == "not_found"


async def test_change_language(session) -> None:
    result = await start(session, language_code="ru")
    user = await services.change_language(session, result.user.id, "en")
    assert user.locale == "en"
    with pytest.raises(ValueError):
        await services.change_language(session, result.user.id, "de")


async def test_change_country_is_set_country(session) -> None:
    assert services.change_country is services.set_country
    result = await start(session)
    country = await services.change_country(session, result.user.id, "KZ")
    assert country.code == "KZ"


# --- consultation + summary ---------------------------------------------------


async def test_request_consultation_creates_record_and_notification(
    session,
) -> None:
    result = await start(session, language_code="ru")
    consultation, notification = await services.request_consultation(
        session, result.user.id
    )
    assert consultation.user_id == result.user.id
    assert consultation.summary == "requested via bot"
    assert consultation.created_by is None
    assert notification.user_id == result.user.id
    # The handler answers the acknowledgement inline: the row only records
    # it (the outbox picks pending rows only, so nothing is sent twice).
    assert notification.status == "sent"
    assert notification.sent_at is not None
    assert notification.text == text("ru", "consultation_requested")

    en_user = await start(session, language_code="en")
    _consultation, en_notification = await services.request_consultation(
        session, en_user.user.id
    )
    assert en_notification.text == text("en", "consultation_requested")


async def test_get_registration_summary_reuse(session) -> None:
    result = await start(session)
    summary = await services.get_registration_summary(session, result.user.id)
    assert summary.current_status == "not_started"
    assert summary.loss_reasons == []


# --- notification outbox processor --------------------------------------------


async def make_bot_user(session, with_account=True, locale="ru"):
    user = User(
        email=f"bot-user-{next(_email_counter)}@example.com",
        locale=locale,
        status="active",
    )
    session.add(user)
    await session.flush()
    tg_id = None
    if with_account:
        tg_id = next(_tg_counter)
        session.add(
            TelegramAccount(user_id=user.id, telegram_user_id=tg_id, is_primary=True)
        )
    await session.commit()
    return user, tg_id


async def get_notification(session_factory, notification_id: int) -> Notification:
    """Read the row in a FRESH session: the processor commits in its own
    session, and the outer session's identity map would serve stale state."""
    async with session_factory() as verify:
        return await verify.get(Notification, notification_id)


async def test_outbox_delivers_pending_and_marks_sent(session_factory) -> None:
    session = session_factory()
    user, tg_id = await make_bot_user(session)
    notification = Notification(user_id=user.id, text="Привет из TGI")
    session.add(notification)
    await session.commit()

    delivered: list[tuple[int, str]] = []

    async def sender(chat_id: int, message: str) -> None:
        delivered.append((chat_id, message))

    processed = await services.process_pending_notifications(session_factory, sender)
    assert processed == 1
    assert delivered == [(tg_id, "Привет из TGI")]

    refreshed = await get_notification(session_factory, notification.id)
    assert refreshed.status == "sent"
    assert refreshed.sent_at is not None
    assert refreshed.error is None


async def test_outbox_sender_error_marks_failed(session_factory) -> None:
    session = session_factory()
    user, _tg_id = await make_bot_user(session)
    notification = Notification(user_id=user.id, text="will fail")
    session.add(notification)
    await session.commit()

    async def failing_sender(chat_id: int, message: str) -> None:
        raise RuntimeError("telegram is down")

    processed = await services.process_pending_notifications(
        session_factory, failing_sender
    )
    assert processed == 1
    refreshed = await get_notification(session_factory, notification.id)
    assert refreshed.status == "failed"
    assert refreshed.error == "telegram is down"
    assert refreshed.sent_at is None


async def test_outbox_user_without_telegram_account_fails(
    session_factory,
) -> None:
    session = session_factory()
    user, _ = await make_bot_user(session, with_account=False)
    notification = Notification(user_id=user.id, text="no chat")
    session.add(notification)
    await session.commit()

    async def sender(chat_id: int, message: str) -> None:  # pragma: no cover
        raise AssertionError("must not be called")

    processed = await services.process_pending_notifications(session_factory, sender)
    assert processed == 1
    refreshed = await get_notification(session_factory, notification.id)
    assert refreshed.status == "failed"
    assert refreshed.error == "user has no telegram account"


async def test_outbox_error_truncated_to_column(session_factory) -> None:
    session = session_factory()
    user, _tg_id = await make_bot_user(session)
    notification = Notification(user_id=user.id, text="boom")
    session.add(notification)
    await session.commit()

    async def sender(chat_id: int, message: str) -> None:
        raise RuntimeError("x" * 500)

    await services.process_pending_notifications(session_factory, sender)
    refreshed = await get_notification(session_factory, notification.id)
    assert len(refreshed.error) == 255
