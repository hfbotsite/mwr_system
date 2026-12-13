"""D-075 (owner, 13.12.2026): /start asks the LANGUAGE and the COUNTRY
before the survey; the CRM shows both on the leads and the consultations
pages."""

import datetime as dt
from datetime import timezone
from types import SimpleNamespace

from aiogram.types import Chat, Message
from aiogram.types import User as TgUser

from app.bot import survey, survey_handlers, survey_service
from app.bot.handlers import CountrySelection, on_country_chosen
from app.bot.survey_handlers import OnboardingStates
from app.models.identity import User
from conftest import PROTECTED
from test_bot_intents import make_bot_user
from test_bot_survey_d066 import FakeState, _msg, _wire


def _sent_texts(sent) -> list[str]:
    return [body for body, _ in sent]


def _keyboards(sent) -> list[object]:
    return [markup for _, markup in sent]


async def test_new_user_is_asked_language_first(session, session_factory, monkeypatch) -> None:
    """A brand-new person (no survey row) gets the language question —
    not the value question (owner: nobody skips the language/country)."""
    user, tg_id = await make_bot_user(session, locale="ru")
    sent: list = []
    _wire(monkeypatch, session_factory, user, sent)
    state = FakeState()

    await survey_handlers.resume(_msg(tg_id, "/start"), user, state)

    bodies = _sent_texts(sent)
    assert any("Выберите язык" in body for body in bodies)
    assert not any("наивысшую ценность" in body for body in bodies)
    # The two language buttons are readable in either language.
    labels = [
        btn.text
        for markup in _keyboards(sent)
        if markup is not None
        for row in getattr(markup, "keyboard", [])
        for btn in row
    ]
    assert "Русский" in labels and "English" in labels
    assert state.state == OnboardingStates.language.state


async def test_language_choice_stored_and_country_asked(session, session_factory, monkeypatch) -> None:
    """«English»: the profile locale switches, the survey answer marker is
    stored, the country list opens."""
    user, tg_id = await make_bot_user(session, locale="ru")
    sent: list = []
    _wire_handlers(monkeypatch, session_factory, user, sent)
    state = FakeState()
    await state.set_state(OnboardingStates.language)

    await survey_handlers.on_onboarding_language(_msg(tg_id, "English"), state)

    await session.refresh(user)
    assert user.locale == "en"
    row = await survey_service.get_survey(session, user.id)
    assert row is not None
    assert (row.answers or {}).get(survey.LANGUAGE_STEP) == ["en"]
    assert state.state == CountrySelection.waiting_country.state
    # The locale has already switched: the country prompt is in English
    # (the Russian wording stays accepted for the mixed-language input).
    assert any(
        "Select your country" in body or "Выберите вашу страну" in body
        for body in _sent_texts(sent)
    )


async def test_country_choice_completes_onboarding_and_survey_starts(
    session, session_factory, monkeypatch
) -> None:
    """A pressed country: profile country_code (→ Geo analytics), the
    survey marker, then the value question."""
    user, tg_id = await make_bot_user(session, locale="ru")
    sent: list = []
    _wire_handlers(monkeypatch, session_factory, user, sent)
    row = await survey_service.start_survey(session, user.id)
    await survey_service.save_picks(
        session, row, survey.LANGUAGE_STEP, ["ru"], done=False
    )
    state = FakeState()
    await state.set_state(CountrySelection.waiting_country)

    await on_country_chosen(_msg(tg_id, "Казахстан"), state)

    await session.refresh(user)
    assert user.country_code == "KZ"
    await session.refresh(row)
    assert (row.answers or {}).get(survey.COUNTRY_STEP) == ["KZ"]
    assert state.state == "SurveyStates:step"
    assert any("наивысшую ценность" in body for body in _sent_texts(sent))


async def test_completed_survey_user_is_asked_language_once(
    session, session_factory, monkeypatch
) -> None:
    """A person whose survey is complete but who never went through the
    onboarding (pre-D-075) is asked the language once on /start."""
    user, tg_id = await make_bot_user(session, locale="ru")
    row = await survey_service.start_survey(session, user.id)
    row.answers = {
        survey.FIRST: ["v2"],
        "income_level": ["i1"],
        "investment": ["n1"],
        "training_form": ["zoom"],
        "sales_attitude": ["s1"],
        "payout_frequency": ["p_day"],
        "career_view": ["c1"],
    }
    row.step = survey.RESULT
    await session.commit()
    sent: list = []
    _wire(monkeypatch, session_factory, user, sent)

    await survey_handlers.resume(_msg(tg_id, "/start"), user, FakeState())

    assert any("Выберите язык" in body for body in _sent_texts(sent))
    assert not any("Ваши ответы сохранены" in body for body in _sent_texts(sent))


async def test_onboarded_user_resumes_survey_directly(
    session, session_factory, monkeypatch
) -> None:
    """A person who answered both onboarding questions is never asked them
    again — /start resumes the survey at the stored question."""
    user, tg_id = await make_bot_user(session, locale="ru")
    row = await survey_service.start_survey(session, user.id)
    await survey_service.save_picks(
        session, row, survey.LANGUAGE_STEP, ["ru"], done=False
    )
    await survey_service.save_picks(
        session, row, survey.COUNTRY_STEP, ["KZ"], done=False
    )
    sent: list = []
    _wire(monkeypatch, session_factory, user, sent)

    await survey_handlers.resume(_msg(tg_id, "/start"), user, FakeState())

    bodies = _sent_texts(sent)
    assert not any("Выберите язык" in body for body in bodies)
    assert not any("Выберите вашу страну" in body for body in bodies)
    assert any("наивысшую ценность" in body for body in bodies)


async def test_lost_dialog_memory_mid_onboarding(
    session, session_factory, monkeypatch
) -> None:
    """A person who pressed a survey button before the onboarding is
    finished gets the onboarding question back, not the survey question."""
    user, tg_id = await make_bot_user(session, locale="ru")
    await survey_service.start_survey(session, user.id)  # row without markers
    sent: list = []
    _wire(monkeypatch, session_factory, user, sent)
    state = FakeState()
    await state.set_state(survey_handlers.SurveyStates.step)

    await survey_handlers.on_survey_step(_msg(tg_id, "💼 Финансовое состояние / карьера"), state)

    assert state.state == OnboardingStates.language.state
    assert any("Выберите язык" in body for body in _sent_texts(sent))




async def test_home_pressed_during_country_step_returns_to_onboarding(
    session, session_factory, monkeypatch
) -> None:
    """Review P2: «На главную» is visible on the country keyboard during
    the onboarding — it must show the onboarding question again, never the
    value question."""
    user, tg_id = await make_bot_user(session, locale="ru")
    sent: list = []
    _wire_handlers(monkeypatch, session_factory, user, sent)
    row = await survey_service.start_survey(session, user.id)
    await survey_service.save_picks(
        session, row, survey.LANGUAGE_STEP, ["ru"], done=False
    )
    state = FakeState()
    await state.set_state(CountrySelection.waiting_country)

    await survey_handlers.on_home_pressed(_msg(tg_id, "🏠 На главную"), state)

    bodies = _sent_texts(sent)
    assert not any("наивысшую ценность" in body for body in bodies)
    assert any("Select your country" in body or "Выберите вашу страну" in body for body in bodies)


async def test_country_already_set_is_not_asked_twice(
    session, session_factory, monkeypatch
) -> None:
    """Review P3: the person picked the country before the language (the
    «Сменить страну» button) — after the language question the survey
    resumes directly, the country list is not shown again."""
    user, tg_id = await make_bot_user(session, locale="ru")
    sent: list = []
    _wire(monkeypatch, session_factory, user, sent)
    row = await survey_service.start_survey(session, user.id)
    await survey_service.save_picks(
        session, row, survey.COUNTRY_STEP, ["RU"], done=False
    )
    state = FakeState()
    await state.set_state(OnboardingStates.language)

    await survey_handlers.on_onboarding_language(_msg(tg_id, "English"), state)

    bodies = _sent_texts(sent)
    assert not any(
        "Select your country" in body or "Выберите вашу страну" in body
        for body in bodies
    )
    # The value question in the NEW locale (the language was just switched).
    assert any(
        "наивысшую ценность" in body or "What matters most to you" in body
        for body in bodies
    )


# ---------- CRM display (D-075) ---------------------------------------------


async def test_leads_and_consultations_show_language_and_country(
    client, session
) -> None:
    """GET /leads and GET /consultations carry the person's language and
    the country (in Russian)."""
    from httpx import AsyncClient  # noqa: F401 — the client fixture provides it

    user = User(
        email="d075-crm@example.com",
        display_name="Клиент D-075",
        locale="en",
        country_code="KZ",
        status="active",
    )
    session.add(user)
    await session.commit()
    lead = await client.post(
        "/api/v1/leads", json={"type": "central", "user_id": user.id}, headers=PROTECTED
    )
    assert lead.status_code == 201, lead.text
    consultation = await client.post(
        f"/api/v1/users/{user.id}/consultations",
        json={"summary": "D-075 smoke"},
        headers=PROTECTED,
    )
    assert consultation.status_code == 201, consultation.text

    rows = (await client.get("/api/v1/leads", headers=PROTECTED)).json()
    row = next(r for r in rows if r["user_id"] == user.id)
    assert row["user_locale"] == "en"
    assert row["user_country_name"] == "Казахстан"

    queue = (await client.get("/api/v1/consultations", headers=PROTECTED)).json()
    item = next(c for c in queue["items"] if c["user_id"] == user.id)
    assert item["locale"] == "en"
    assert item["country_name"] == "Казахстан"


# ---------- helpers ----------


def _wire_handlers(monkeypatch, session_factory, user, sent: list) -> None:
    """Wire the GENERAL router handlers (the country press) like ``_wire``
    does for the survey router."""
    import app.bot.handlers as bot_handlers

    async def fake_answer(self, body, **kwargs):
        sent.append((body, kwargs.get("reply_markup")))

    monkeypatch.setattr(Message, "answer", fake_answer)
    monkeypatch.setattr(bot_handlers, "get_session_factory", lambda: session_factory)
    monkeypatch.setattr(survey_handlers, "get_session_factory", lambda: session_factory)

    async def fake_resolve(telegram_user_id_):
        return SimpleNamespace(id=user.id, locale=user.locale)

    monkeypatch.setattr(bot_handlers, "_resolve_bot_user", fake_resolve)

    async def fake_survey_resolve(telegram_user_id_):
        return SimpleNamespace(id=user.id, locale=user.locale)

    monkeypatch.setattr(survey_handlers, "_resolve_user", fake_survey_resolve)
