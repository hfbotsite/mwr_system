"""D-066 (owner, 08.12.2026): the bot survey that replaced the main menu."""

import datetime as dt
from datetime import date, time, timezone
from types import SimpleNamespace

from aiogram import Bot, Dispatcher
from aiogram.fsm.context import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Chat, Message, Update
from aiogram.types import User as TgUser
from sqlalchemy import select

from app.bot import survey, survey_handlers, survey_service
from app.models.audience import Intent
from app.models.content import SchedulerTask
from app.models.audience import UserIntent
from app.models.identity import BotSurvey, User
from app.models.registration import Consultation
from test_bot_intents import make_bot_user, user_intent_rows

FIRST_ROW = ["🌐 RU / EN", "🌍 Сменить страну"]  # the first step only (owner, 09.12.2026)
HOME_ROW = ["🏠 На главную"]
BACK_ROW = ["⬅️ Назад"]  # under «На главную» on later screens
NEXT_ROW = ["⬅️ Назад", "Далее ➡️"]  # a multi-select question: they halve the screen


async def _onboarded(session, user_id: int) -> None:
    """D-075: pre-fill the onboarding marker (language + country) so the
    survey-specific tests are not diverted to the language question."""
    row = await survey_service.start_survey(session, user_id)
    await survey_service.save_picks(
        session, row, survey.LANGUAGE_STEP, ["ru"], done=False
    )
    await survey_service.save_picks(
        session, row, survey.COUNTRY_STEP, ["RU"], done=False
    )


class FakeState:
    """Minimal FSMContext stand-in."""

    def __init__(self) -> None:
        self.state = None
        self.data: dict = {}

    async def set_state(self, value) -> None:
        self.state = value

    async def set_data(self, value) -> None:
        self.data = dict(value or {})

    async def update_data(self, **kwargs) -> None:
        self.data.update(kwargs)

    async def get_data(self) -> dict:
        return dict(self.data)

    async def get_state(self):
        return self.state


def _msg(tg_id: int, body: str) -> Message:
    return Message(
        message_id=1,
        date=dt.datetime.now(timezone.utc),
        chat=Chat(id=tg_id, type="private"),
        from_user=TgUser(id=tg_id, is_bot=False, first_name="Ivan"),
        text=body,
    )


def _wire(monkeypatch, session_factory, user: User, sent: list) -> None:
    async def fake_answer(self, body, **kwargs):
        sent.append((body, kwargs.get("reply_markup")))

    monkeypatch.setattr(Message, "answer", fake_answer)
    monkeypatch.setattr(
        survey_handlers, "get_session_factory", lambda: session_factory
    )

    async def fake_resolve(telegram_user_id_):
        return SimpleNamespace(id=user.id, locale=user.locale)

    monkeypatch.setattr(survey_handlers, "_resolve_user", fake_resolve)


async def _intent_codes(session, user_id: int) -> list[str]:
    return list(
        (
            await session.execute(
                select(Intent.code)
                .join(UserIntent, UserIntent.intent_id == Intent.id)
                .where(UserIntent.user_id == user_id)
                .order_by(UserIntent.id)
            )
        ).scalars().all()
    )


# ---------- the definition ----------

def test_every_step_has_unique_options_in_both_languages() -> None:
    for step in survey.STEPS.values():
        codes = [option.code for option in step.options]
        assert len(codes) == len(set(codes)), step.code
        for option in step.options:
            assert option.ru.strip() and option.en.strip(), option.code
    city_codes = [o.code for cities in survey.CITIES.values() for o in cities]
    assert len(city_codes) == len(set(city_codes))
    # The owner's list named one interest twice: it is one option.
    labels_ru = [o.ru for o in survey.STEPS["travel_interests"].options]
    assert len(labels_ru) == len(set(labels_ru))
    # Australia and the Caribbean are stubs until their tour cards arrive.
    assert survey.READY_CONTINENTS == {
        "africa", "asia", "central_america", "europe", "north_america", "south_america"
    }
    assert {o.code for o in survey.CITIES["europe"]} >= {"paris", "athens", "moscow"}


def test_next_step_follows_the_two_branches() -> None:
    assert survey.next_step({}) == "value"
    assert survey.next_step({"value": ["v1"]}) == "continent"
    assert survey.next_step({"value": ["v4"]}) == "continent"
    for code in ("v2", "v3"):
        assert survey.next_step({"value": [code]}) == "income_level"
    done = {
        "value": ["v1"], "continent": ["asia"], "city": ["singapore"],
        "companions": ["alone"], "budget": ["b1"],
    }
    # The interests belong to the travel branch and follow the budget.
    assert survey.next_step(done) == "travel_interests"
    done["travel_interests"] = ["t_photo"]
    assert survey.next_step(done) == survey.RESULT
    assert "travel_interests" not in survey.INCOME_CHAIN
    income = {"value": ["v2"]}
    for step in survey.INCOME_CHAIN:
        assert survey.next_step(income) == step
        income[step] = ["x"]
    assert survey.next_step(income) == survey.RESULT
    # A cleared multi-select answer asks its question again.
    assert survey.next_step({**done, "city": []}) == "city"


def test_pick_rules() -> None:
    city, interests = survey.STEPS["city"], survey.STEPS["travel_interests"]
    assert survey.pick_error(city, ["a", "b"]) is None
    assert survey.pick_error(city, ["a", "b", "c"]) == "city_too_many"
    assert survey.pick_error(city, []) == "pick_minimum"
    assert survey.pick_error(interests, [str(n) for n in range(6)]) is None
    assert survey.pick_error(interests, []) == "pick_minimum"
    assert survey.pick_error(survey.STEPS["value"], ["v1"]) is None


def test_option_matches_in_either_language() -> None:
    options = survey.STEPS["budget"].options
    assert survey.option_by_label(options, " 3000$ и более ").code == "b3"
    assert survey.option_by_label(options, "$1,500 to $3,000").code == "b2"
    assert survey.option_by_label(options, "nonsense") is None
    # A pressed button is recognised even if its text comes back without the
    # emoji style mark or with other spacing (owner's report 09.12.2026).
    value_options = survey.STEPS["value"].options
    assert survey.option_by_label(value_options, value_options[3].ru.replace("\ufe0f", "")).code == "v4"
    assert survey.option_by_label(value_options, "  ✈  Путешествия / развлечения /    здоровье / комфорт ").code == "v4"
    assert survey.plain("a\n  b") == "a b"
    # The tick of a chosen option never hides the answer.
    assert survey.option_by_label(value_options, "\u2713 " + value_options[0].ru).code == "v1"
    assert survey.step_options(survey.STEPS["city"], {"continent": ["asia"]}) == survey.CITIES["asia"]


def test_branch_intent_and_day_label() -> None:
    assert survey.branch_intent("v1") == "travel_user"
    assert survey.branch_intent("v4") == "travel_user"
    assert survey.branch_intent("v2") == "passive_income"
    assert survey.branch_intent("v3") == "passive_income"
    friday = date(2026, 12, 11)  # a Friday
    assert survey.day_label(friday, "ru") == "пт 11.12"
    assert survey.day_label(friday, "en") == "Fri 11 Dec"
    assert survey.consultation_title("ru", "anna", 5) == "Консультация для пользователя @anna"
    assert survey.consultation_title("ru", None, 5) == "Консультация для пользователя #5"
    # Zones in the Windows style: the offset and the cities.
    assert survey.zone_label(3, "ru") == "(UTC+03:00) Москва, Санкт-Петербург, Стамбул"
    assert survey.zone_label(-8, "en") == "(UTC−08:00) Pacific Time (US & Canada)"
    assert survey.zone_label(0, "ru") == "(UTC) Дублин, Лиссабон, Лондон"
    assert survey.zone_by_label("(UTC+02:00) Athens, Kyiv, Cairo") == 2
    assert survey.zone_by_label("UTC+2") is None
    # The long option breaks where the bot put the break, on every device.
    long_option = survey.STEPS["value"].options[3]
    assert long_option.ru == "✈️ Путешествия / развлечения /\nздоровье / комфорт"
    assert long_option.en == "✈️ Travel / entertainment /\nhealth / comfort"
    # …and the stored answer reads on one line.
    assert survey.answers_ru({"value": ["v4"]}) == [
        ("Ценность", "Путешествия / развлечения / здоровье / комфорт"),  # no emoji accent on paper
    ]
    # «Назад»: the previous question of the branch, then the first one.
    done = {"value": ["v1"], "continent": ["asia"], "city": ["tokyo"], "companions": ["alone"]}
    assert survey.previous_step("budget", done) == "companions"
    assert survey.previous_step("continent", done) == "value"
    assert survey.previous_step("value", done) is None
    assert survey.previous_step("income_level", {"value": ["v2"]}) == "value"
    assert survey.previous_step("city", {"value": ["v4"]}) == "continent"
    assert len({survey.zone_label(o, "ru") for o in survey.UTC_OFFSETS}) == 21
    # Every question has a Russian name for the staff.
    assert set(survey.STEP_TITLES_RU) == set(survey.STEPS)


# ---------- storage and booking ----------

async def test_income_answer_declares_the_income_interest(session) -> None:
    user, _ = await make_bot_user(session)
    await survey_service.declare_branch_interest(session, user.id, "v3")
    rows = await user_intent_rows(session, user.id)
    assert rows[-1].source == "bot"
    assert await _intent_codes(session, user.id) == ["passive_income"]


async def test_booking_creates_organizer_task_and_consultation(session) -> None:
    user, _ = await make_bot_user(session)
    task_id = await survey_service.book_consultation(
        session, user.id, date(2026, 12, 20), time(15, 0), 3
    )
    task = await session.get(SchedulerTask, task_id)
    assert task.title == "Консультация для пользователя @tguser"
    assert (task.task_date, task.task_time) == (date(2026, 12, 20), time(15, 0))
    assert "UTC+3" in task.note
    consultation = await session.scalar(
        select(Consultation).where(Consultation.user_id == user.id)
    )
    assert consultation.status == "new"
    assert consultation.consultation_date == dt.datetime(2026, 12, 20, 15, 0)
    assert consultation.summary.endswith("(UTC+3)")

    # One open request per person (D-053): a second booking adds the task
    # for the staff and does not open a second request.
    second_id = await survey_service.book_consultation(
        session, user.id, date(2026, 12, 21), time(9, 0), 3
    )
    assert second_id != task_id
    open_rows = (
        await session.execute(
            select(Consultation).where(
                Consultation.user_id == user.id, Consultation.status == "new"
            )
        )
    ).scalars().all()
    assert len(open_rows) == 1


# ---------- the dialog ----------

async def test_travel_branch_to_the_result_screen(
    monkeypatch, session, session_factory
) -> None:
    user, tg_id = await make_bot_user(session)
    sent: list = []
    _wire(monkeypatch, session_factory, user, sent)
    state = FakeState()

    async def press(label: str) -> None:
        await survey_handlers.on_survey_step(_msg(tg_id, label), state)

    await _onboarded(session, user.id)
    await survey_handlers.resume(_msg(tg_id, "/start"), user, state)
    assert "наивысшую ценность" in sent[-1][0]
    assert [b.text for b in sent[-1][1].keyboard[-1]] == FIRST_ROW

    await press("❤️ Любовь / семья / отношения")
    assert "Куда вы мечтаете поехать?" in sent[-1][0]
    # «На главную», and «Назад» under it.
    assert [b.text for b in sent[-1][1].keyboard[-2]] == HOME_ROW
    assert [b.text for b in sent[-1][1].keyboard[-1]] == BACK_ROW

    # A continent without tours: the bot says so and asks again.
    await press("🏝 Карибы")
    assert "скоро появятся" in sent[-1][0] and "Куда вы мечтаете поехать?" in sent[-1][0]

    await press("🏯 Азия")
    assert "Выберите город" in sent[-1][0]
    assert [b.text for b in sent[-1][1].keyboard[0]] == NEXT_ROW
    # «Далее» without a choice: the person is asked to choose; the question
    # and its buttons stay on the screen.
    await press("Далее ➡️")
    assert sent[-1][0].startswith("Сделайте свой выбор. Выберите 1 или несколько пунктов.")
    assert "Выберите город" in sent[-1][0]
    assert [b.text for b in sent[-1][1].keyboard[0]] == NEXT_ROW
    await press("Сингапур")
    # A repeated press on the chosen city confirms the choice and moves on
    # (it used to remove the pick and keep the person on the question).
    await press("Сингапур")
    assert "Кто поедет с вами?" in sent[-1][0], sent[-1][0]
    await survey_handlers.on_back_pressed(_msg(tg_id, "⬅️ Назад"), state)
    assert "Выберите город" in sent[-1][0]
    await press("Пекин, Китай")
    assert sent[-1][0].startswith("Выбрано: ")
    ticked = [b.text for row in sent[-1][1].keyboard for b in row if b.text.startswith("✓")]
    assert sorted(ticked) == ["✓ Пекин, Китай", "✓ Сингапур"]
    await press("Фукуок, Вьетнам")  # a third city is refused
    assert "не больше двух городов" in sent[-1][0]

    await press("Далее ➡️")
    assert "Кто поедет с вами?" in sent[-1][0]
    await press("Семья (2 взрослых и 2 ребёнка)")
    assert "Какой у вас бюджет?" in sent[-1][0]
    # The same answer again, now on the budget question: the bot says it is
    # already accepted instead of asking to make a choice.
    await press("Семья (2 взрослых и 2 ребёнка)")
    assert sent[-1][0].startswith("Этот ответ уже принят.")
    assert "Какой у вас бюджет?" in sent[-1][0]
    await press("3000$ и более")
    assert "Чем хотели бы заниматься в путешествиях?" in sent[-1][0]
    await press("Фототуры")
    await press("Далее ➡️")

    # The result screen (D-076): ONE message — the «На главную» hint
    # carries the inline buttons; the «Спасибо! Ваши ответы сохранены»
    # line is removed by the owner's decision.
    body, markup = sent[-1]
    assert body == survey.t("ru", "home_hint")
    buttons = [b for row in markup.inline_keyboard for b in row]
    assert buttons[-1].text == "🌿 Нужна персональная консультация"
    # No channel in the test database: the channel button is absent here.
    assert all(b.text != survey.t("ru", "learn_more") for b in buttons)
    assert survey.t("ru", "learn_more") == "🌸 Подписаться на наш канал"
    assert survey.t("en", "learn_more") == "🌸 Subscribe to our channel"
    assert state.state is None

    async with session_factory() as check:
        row = await survey_service.get_survey(check, user.id)
        assert row.step == survey.RESULT and row.completed_at is not None
        assert row.answers["city"] == ["singapore", "beijing"]
        assert row.answers["budget"] == ["b3"]
        assert row.answers["travel_interests"] == ["t_photo"]
        assert await _intent_codes(check, user.id) == ["travel_user"]

    # A returning person is not asked again: the result screen comes back.
    sent.clear()
    await _onboarded(session, user.id)
    await survey_handlers.resume(_msg(tg_id, "/start"), user, state)
    assert sent[-1][0] == survey.t("ru", "home_hint")


async def test_income_branch_and_unknown_text(
    monkeypatch, session, session_factory
) -> None:
    user, tg_id = await make_bot_user(session)
    sent: list = []
    _wire(monkeypatch, session_factory, user, sent)
    state = FakeState()
    await _onboarded(session, user.id)
    await survey_handlers.resume(_msg(tg_id, "/start"), user, state)
    await survey_handlers.on_survey_step(
        _msg(tg_id, "🤝 Окружение / общение / саморазвитие"), state
    )
    assert "Желаемый уровень дохода" in sent[-1][0]
    async with session_factory() as check:
        row = await survey_service.get_survey(check, user.id)
        assert row.answers == {"value": ["v3"], survey.LANGUAGE_STEP: ["ru"], survey.COUNTRY_STEP: ["RU"]}  # D-075 markers kept
    await survey_handlers.on_survey_step(_msg(tg_id, "привет"), state)
    assert (
        "Желаемый уровень дохода" in sent[-1][0]
        and "Сделайте свой выбор. Выберите 1 пункт." in sent[-1][0]
    )
    assert [b.text for b in sent[-1][1].keyboard[-1]] == BACK_ROW


async def test_zoom_booking_screens_create_the_task(
    monkeypatch, session, session_factory
) -> None:
    user, tg_id = await make_bot_user(session)
    sent: list = []
    _wire(monkeypatch, session_factory, user, sent)
    state = FakeState()
    await state.set_state(survey_handlers.SurveyStates.day)
    today = date.today()
    await survey_handlers.on_booking_step(
        _msg(tg_id, survey.day_label(today, "ru")), state  # not offered (starts tomorrow)
    )
    assert state.state == survey_handlers.SurveyStates.day
    await survey_handlers.on_booking_step(
        _msg(tg_id, survey.day_label(today + dt.timedelta(days=2), "ru")), state
    )
    assert state.state == survey_handlers.SurveyStates.clock
    await survey_handlers.on_booking_step(_msg(tg_id, "15:00"), state)
    assert state.state == survey_handlers.SurveyStates.zone
    await survey_handlers.on_booking_step(_msg(tg_id, survey.zone_label(3, "ru")), state)
    # D-076: send_result emits one message, so the booked one is sent[-2].
    assert f"15:00 ({survey.zone_label(3, "ru")})" in sent[-2][0]
    assert [b.text for b in sent[-2][1].keyboard[-1]] == HOME_ROW
    async with session_factory() as check:
        task = await check.scalar(select(SchedulerTask))
        assert task.task_date == today + dt.timedelta(days=2)
        assert task.task_time == time(15, 0)
        # The employee sees the client, the moment and the survey answers.
        assert "Клиент: Bot User (@tguser)." in task.note
        assert "2026-12-09 15:00" not in task.note
    assert state.state is None
    assert await session.scalar(select(BotSurvey).where(BotSurvey.user_id == user.id)) is None


async def test_home_button_keeps_the_answers(monkeypatch, session, session_factory) -> None:
    user, tg_id = await make_bot_user(session)
    sent: list = []
    _wire(monkeypatch, session_factory, user, sent)
    state = FakeState()

    async def press(label: str) -> None:
        await survey_handlers.on_survey_step(_msg(tg_id, label), state)

    await _onboarded(session, user.id)
    await survey_handlers.resume(_msg(tg_id, "/start"), user, state)
    await press(survey.STEPS["value"].options[3].ru)
    await press("🦁 Африка")
    # A single-choice question shows no tick on the chosen option.
    assert not any(
        button.text.startswith("✓")
        for row in sent[-1][1].keyboard
        for button in row
    ), "a tick belongs to multi-select questions only"
    # A repeated press on the chosen continent is the same answer: the
    # survey moves on to the cities instead of waiting for another choice.
    await press("🦁 Африка")
    assert "Выберите город" in sent[-1][0]
    await survey_handlers.on_home_pressed(_msg(tg_id, "🏠 На главную"), state)
    assert "наивысшую ценность" in sent[-1][0]
    assert [b.text for b in sent[-1][1].keyboard[-1]] == FIRST_ROW
    # The same first answer: the person is back where they were.
    await press(survey.STEPS["value"].options[3].ru)
    assert "Выберите город" in sent[-1][0]
    # Another first answer: the old branch does not apply any more.
    await survey_handlers.on_home_pressed(_msg(tg_id, "🏠 Home"), state)
    await press("💼 Финансовое состояние / карьера")
    assert "Желаемый уровень дохода" in sent[-1][0]
    async with session_factory() as check:
        row = await survey_service.get_survey(check, user.id)
        assert row.answers == {"value": ["v2"], survey.LANGUAGE_STEP: ["ru"], survey.COUNTRY_STEP: ["RU"]}  # D-075 markers kept


async def _feed(bot: Bot, dispatcher: Dispatcher, storage: MemoryStorage, tg_id: int, label: str):
    await dispatcher.feed_update(
        bot,
        Update(
            update_id=1,
            message=_msg(tg_id, label),
        ),
    )


async def test_booking_buttons_reach_their_handler_through_the_dispatcher(
    monkeypatch, session, session_factory
) -> None:
    """The owner's report of 09.12.2026: a pressed day was answered with
    «Я пока понимаю только кнопки меню». The booking screens must be
    reached through the real router chain, not only by a direct call."""
    from app.bot import handlers

    user, tg_id = await make_bot_user(session)
    sent: list = []
    _wire(monkeypatch, session_factory, user, sent)

    async def fake_resolve(telegram_user_id_):
        return SimpleNamespace(id=user.id, locale=user.locale)

    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve)
    monkeypatch.setattr(handlers, "get_session_factory", lambda: session_factory)

    storage = MemoryStorage()
    await _onboarded(session, user.id)
    dispatcher = Dispatcher(storage=storage)
    dispatcher.include_router(survey_handlers.router)
    dispatcher.include_router(handlers.router)
    bot = Bot(token="1:abc")  # never reaches Telegram: answer is patched above
    key = StorageKey(bot_id=bot.id, chat_id=tg_id, user_id=tg_id)
    today = date.today()

    await storage.set_state(key, survey_handlers.SurveyStates.day)
    await _feed(bot, dispatcher, storage, tg_id, survey.day_label(today + dt.timedelta(days=3), "ru"))
    assert await storage.get_state(key) == "SurveyStates:clock", sent[-1][0]
    assert "На какое время?" in sent[-1][0]
    assert [b.text for b in sent[-1][1].keyboard[-1]] == BACK_ROW
    await _feed(bot, dispatcher, storage, tg_id, "18:00")
    assert await storage.get_state(key) == "SurveyStates:zone", sent[-1][0]
    await _feed(bot, dispatcher, storage, tg_id, survey.zone_label(2, "en"))
    assert await storage.get_state(key) is None
    assert "18:00 (" in sent[-2][0] and "UTC+02:00" in sent[-2][0], [m[0] for m in sent]
    async with session_factory() as check:
        task = await check.scalar(select(SchedulerTask))
        assert (task.task_date, task.task_time) == (today + dt.timedelta(days=3), time(18, 0))

    # After a bot restart the dialog memory is gone (no state) while the
    # answers are stored: a pressed button brings the person back to the
    # current question instead of the general "menu buttons" reply.
    sent.clear()
    async with session_factory() as check:
        row = await survey_service.start_survey(check, user.id)
        row.step = "value"
        await check.commit()
    await storage.set_state(key, None)
    await _feed(bot, dispatcher, storage, tg_id, "случайный текст")
    assert "наивысшую ценность" in sent[-1][0], [m[0] for m in sent]
    assert "Сделайте свой выбор. Выберите 1 пункт." in sent[-1][0]
    assert await storage.get_state(key) == "SurveyStates:step"
    assert [b.text for b in sent[-1][1].keyboard[-1]] == FIRST_ROW
    await storage.set_state(key, None)

    # «На главную» with no dialog state (after the result screen) also
    # goes to the survey router, not to the free-text answer.
    sent.clear()
    await _feed(bot, dispatcher, storage, tg_id, "🏠 На главную")
    assert "наивысшую ценность" in sent[-1][0], [m[0] for m in sent]
    # The service buttons work in the middle of the survey: they are matched
    # before the current question takes any text.
    sent.clear()
    await storage.set_state(key, survey_handlers.SurveyStates.step)
    await _feed(bot, dispatcher, storage, tg_id, "🌍 Сменить страну")
    assert await storage.get_state(key) == "CountrySelection:waiting_country", [m[0] for m in sent]
    assert "наивысшую ценность" not in sent[-1][0]
    await storage.set_state(key, survey_handlers.SurveyStates.step)
    await _feed(bot, dispatcher, storage, tg_id, "🏠 На главную")
    assert "наивысшую ценность" in sent[-1][0]
    assert await storage.get_state(key) == "SurveyStates:step"
    # A chosen option without the emoji style mark is still recognised.
    await _feed(bot, dispatcher, storage, tg_id, "✈ Путешествия / развлечения / здоровье / комфорт")
    assert "Куда вы мечтаете поехать?" in sent[-1][0], [m[0] for m in sent]

    # The routers are shared with the application: let other tests attach
    # them to their own dispatcher.
    for shared in (survey_handlers.router, handlers.router):
        shared._parent_router = None
    await dispatcher.storage.close()


async def test_back_button_returns_to_the_previous_question(
    monkeypatch, session, session_factory
) -> None:
    user, tg_id = await make_bot_user(session)
    sent: list = []
    _wire(monkeypatch, session_factory, user, sent)
    state = FakeState()

    async def press(label: str) -> None:
        await survey_handlers.on_survey_step(_msg(tg_id, label), state)

    async def back() -> None:
        await survey_handlers.on_back_pressed(_msg(tg_id, "⬅️ Назад"), state)

    await _onboarded(session, user.id)
    await survey_handlers.resume(_msg(tg_id, "/start"), user, state)
    await press("❤️ Любовь / семья / отношения")
    await press("🏯 Азия")
    await press("Токио, Япония")
    await press("Далее ➡️")
    assert "Кто поедет с вами?" in sent[-1][0]
    await back()
    assert "Выберите город" in sent[-1][0], "one question back"
    # The earlier pick is kept and shown with a tick.
    ticked = [b.text for row in sent[-1][1].keyboard for b in row if b.text.startswith("✓")]
    assert ticked == ["✓ Токио, Япония"]
    await back()
    assert "Куда вы мечтаете поехать?" in sent[-1][0]
    await back()
    assert "наивысшую ценность" in sent[-1][0]
    # The first question has nothing to go back to.
    assert [b.text for b in sent[-1][1].keyboard[-1]] == FIRST_ROW
    await back()
    assert "наивысшую ценность" in sent[-1][0]

    # While booking: time → day, day → the result screen.
    await state.set_state(survey_handlers.SurveyStates.clock)
    await state.set_data({"day": "2026-12-20"})
    await back()
    assert await state.get_state() == survey_handlers.SurveyStates.day
    await back()
    assert await state.get_state() is None
    assert sent[-1][0] == survey.t("ru", "home_hint")


async def test_learn_more_press_is_stored_and_answers_with_the_channel(
    monkeypatch, session, session_factory
) -> None:
    """D-068: «Изучить подробности» is a callback — the press is stored
    (the CRM shows «Подписался на канал») and the channel link follows."""
    from sqlalchemy import select

    from app.models.content import PublishingChannel
    from app.models.crm import Lead

    session.add(
        PublishingChannel(
            code="telegram_d068",
            chat_id="@d068channel",
            language="ru",
            kind="telegram",
            is_active=True,
        )
    )
    await session.commit()
    user, tg_id = await make_bot_user(session)
    from app.models.identity import BotSurvey

    session.add(
        BotSurvey(
            user_id=user.id,
            step=survey.RESULT,
            answers={
                "value": ["v1"], "continent": ["asia"], "city": ["singapore"],
                "companions": ["alone"], "budget": ["b1"],
            },
        )
    )
    await session.commit()
    sent: list = []
    _wire(monkeypatch, session_factory, user, sent)
    await _onboarded(session, user.id)
    await survey_handlers.resume(_msg(tg_id, "/start"), user, FakeState())
    # On the result screen the button is a callback, not a plain link:
    # a link would not tell the bot anything about the press.
    learn = next(
        button
        # D-076: the buttons ride on the «На главную» hint message.
        for row in sent[-1][1].inline_keyboard
        for button in row
        if button.text == survey.t("ru", "learn_more")
    )
    assert learn.callback_data == "survey:learn"

    sent.clear()
    acknowledged: list = []

    async def acknowledge() -> None:
        acknowledged.append(1)

    callback = SimpleNamespace(
        data="survey:learn",
        from_user=SimpleNamespace(id=tg_id),
        # A real Message: its patched answer records what the bot sends.
        message=_msg(tg_id, "Результат опроса"),
        answer=acknowledge,
    )
    await survey_handlers.on_learn_more_pressed(callback, FakeState())

    async with session_factory() as check:
        row = await survey_service.get_survey(check, user.id)
        assert row.channel_opened_at is not None
        assert await check.scalar(select(Lead.id).where(Lead.user_id == user.id))
    link = next(
        button
        for _, markup in sent
        if markup is not None
        for row in markup.inline_keyboard
        for button in row
        if getattr(button, "url", None)
    )
    assert link.url == "https://t.me/d068channel"
    assert acknowledged == [1]
