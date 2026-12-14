"""D-066 (owner, 08.12.2026): handlers of the bot survey.

The survey (``survey.py``) replaced the main menu. The dialog memory
(aiogram FSM) only names the screen the person is looking at; the answers
are stored by ``survey_service.py``, so the survey resumes where it
stopped — after a restart, a language switch or a country change.

Screens: one state per survey question, three for the booking of a Zoom
consultation (day → time → time zone). The two bottom buttons — «RU / EN»
and the country — work on every screen: this router is included BEFORE
the general bot router and takes these labels in any state.
"""

import logging
from datetime import date, time, timedelta
from typing import Optional

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)
from sqlalchemy import select

from app.bot import survey, survey_service
from app.bot.survey import plain
from app.bot.services import change_language, ensure_pool_lead
from app.bot.texts import MENU_LABELS, MINI_APP_LABEL, text
from app.core.config import get_settings
from app.core.db import get_session_factory
from app.models.identity import TelegramAccount, User

logger = logging.getLogger(__name__)
router = Router(name="bot_survey")

_CALLBACK_CONSULT = "survey:consult"
_CALLBACK_LEARN = "survey:learn"
_LANGUAGE_LABELS = frozenset(MENU_LABELS["language"].values())
_COUNTRY_LABELS = frozenset(MENU_LABELS["country"].values())
_BOOKING_STATES = ("SurveyStates:day", "SurveyStates:clock", "SurveyStates:zone")


def _is_one_of(labels: frozenset[str]):
    """Message filter: the pressed button is one of ``labels`` (compared
    through ``plain``)."""
    wanted = frozenset(plain(label) for label in labels)

    def check(message: Message) -> bool:
        return bool(message.text) and plain(message.text) in wanted

    return check


class SurveyStates(StatesGroup):
    """The screen the person is looking at (the answers are in the DB)."""

    step = State()
    day = State()
    clock = State()
    zone = State()


class OnboardingStates(StatesGroup):
    """D-075: the language question that opens every first contact (the
    country question reuses the general CountrySelection flow)."""

    language = State()


# ---------- keyboards ----------

def _pack(labels: list[str]) -> list[list[str]]:
    """Two short buttons per row; a long one (a city with its country, a
    cruise) takes a row of its own."""
    rows: list[list[str]] = []
    for label in labels:
        if rows and len(rows[-1]) == 1 and len(rows[-1][0]) + len(label) <= 44:
            rows[-1].append(label)
        else:
            rows.append([label])
    return rows


_HOME_LABELS = frozenset(MENU_LABELS["home"].values())
_BACK_LABELS = frozenset(MENU_LABELS["back"].values())


def keyboard(
    rows: list[list[str]],
    locale: str,
    first: bool = False,
    back: bool = False,
    with_next: bool = False,
) -> ReplyKeyboardMarkup:
    """Option rows plus the bottom buttons (owner, D-066 as corrected
    09.12.2026): «RU / EN» and the country on the first survey step only;
    «На главную» on every later screen, with «Назад» under it when there
    is a previous question to return to. On a multi-select question
    «Назад» and «Далее» share the top row (the owner: they halve the
    screen)."""
    keyboard = [row for row in rows if row]
    if with_next:
        keyboard.insert(0, [MENU_LABELS["back"][locale], survey.t(locale, "next")])
    if first:
        keyboard.append([MENU_LABELS["language"][locale], MENU_LABELS["country"][locale]])
    else:
        keyboard.append([MENU_LABELS["home"][locale]])
    if back:
        keyboard.append([MENU_LABELS["back"][locale]])
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=btn) for btn in row] for row in keyboard],
        resize_keyboard=True,
    )


def base_keyboard(locale: str) -> ReplyKeyboardMarkup:
    """The bottom button alone («На главную»; used by the general bot
    router too)."""
    return keyboard([], locale)


def _is_stored_answer(step_code: str, answers: dict, label: str) -> bool:
    """The text is the option of ANOTHER question, and the person has
    already given exactly that answer there."""
    for other_code, other_step in survey.STEPS.items():
        if other_code == step_code:
            continue
        found = survey.option_by_label(
            survey.step_options(other_step, answers), label
        )
        if found is not None and found.code in (answers.get(other_code) or []):
            return True
    return False


# ---------- helpers ----------

async def _resolve_user(telegram_user_id: int) -> Optional[User]:
    session_factory = get_session_factory()
    async with session_factory() as session:
        account = (
            await session.execute(
                select(TelegramAccount).where(
                    TelegramAccount.telegram_user_id == telegram_user_id
                )
            )
        ).scalar_one_or_none()
        if account is None:
            return None
        return await session.get(User, account.user_id)


async def _public_channel_handle(locale: str) -> Optional[str]:
    """The channel the «Изучить подробности» link points to."""
    from app.bot.channel_check import public_channel_handle

    session_factory = get_session_factory()
    async with session_factory() as session:
        return await public_channel_handle(session, locale)


async def send_result(message: Message, locale: str) -> None:
    """The end of the survey (both branches): «Подписаться на наш канал»
    (the channel; D-076 renames the former «Изучить подробности») and
    «Нужна персональная консультация». One message: the «На главную» hint
    carries the inline buttons (D-076 removed the «Спасибо! Ваши ответы
    сохранены» line, and Telegram allows one markup per message)."""
    rows: list[list[InlineKeyboardButton]] = []
    # D-068: a URL button would not tell the bot anything; the press is a
    # callback, and the channel link is sent in the answer (the press is
    # what the CRM counts as «Подписался на канал» — the owner's rule).
    handle = await _public_channel_handle(locale)
    if handle is not None:
        rows.append(
            [
                InlineKeyboardButton(
                    text=survey.t(locale, "learn_more"),
                    callback_data=_CALLBACK_LEARN,
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text=survey.t(locale, "consult_ready"),
                callback_data=_CALLBACK_CONSULT,
            )
        ]
    )
    mini_app_url = get_settings().mini_app_url
    if mini_app_url:
        rows.append(
            [InlineKeyboardButton(text=MINI_APP_LABEL[locale], url=mini_app_url)]
        )
    await message.answer(
        survey.t(locale, "home_hint"), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
    )


async def prompt_step(
    message: Message,
    locale: str,
    step_code: str,
    answers: dict,
    prefix: Optional[str] = None,
) -> None:
    """One survey question with its option buttons (the picked options of
    a multi-select question are marked with a tick). ``prefix`` is a line
    put before the question (the picks so far, a hint)."""
    step = survey.STEPS[step_code]
    picks = list(answers.get(step_code) or [])
    labels = [
        # The tick marks a chosen option of a MULTI-select question only:
        # on a single-choice question the pressed text must stay equal
        # to the option (owner's report 09.12.2026: "✓ 🏯 Азия" was not
        # recognised).
        ("✓ " if step.multi and option.code in picks else "") + option.label(locale)
        for option in survey.step_options(step, answers)
    ]
    rows: list[list[str]] = []
    if step.multi:
        # «Назад» stands left of «Далее» here — not under «На главную».
        rows.append([])
    rows.extend(_pack(labels))
    rows = [row for row in rows if row]
    question = survey.t(locale, f"q_{step_code}")
    await message.answer(
        f"{prefix}\n\n{question}" if prefix else question,
        reply_markup=keyboard(
            rows,
            locale,
            first=step_code == survey.FIRST,
            back=step_code != survey.FIRST and not step.multi,
            with_next=step.multi,
        ),
    )


async def resume(message: Message, user: User, state: FSMContext) -> None:
    """Continue the person's survey: the current question, or the result
    screen when the survey is complete. A person without a survey starts
    at the first question. D-075: the language and the country are asked
    first — nobody reaches the value question without them."""
    session_factory = get_session_factory()
    async with session_factory() as session:
        row = await survey_service.start_survey(session, user.id)
        step_code, answers = row.step, dict(row.answers or {})
    if step_code == survey.RESULT and _onboarding_done(answers):
        await state.set_state(None)
        await send_result(message, user.locale)
        return
    if await _onboarding_gate(message, user, state, answers):
        return
    if step_code == survey.RESULT:
        # Defensive: the gate above has just been finished by the person
        # (language → country) and the survey itself is already complete.
        await state.set_state(None)
        await send_result(message, user.locale)
        return
    await state.set_state(SurveyStates.step)
    await prompt_step(message, user.locale, step_code, answers)


def _onboarding_done(answers: dict) -> bool:
    """True when the person answered both onboarding questions (D-075)."""
    return bool(answers.get(survey.LANGUAGE_STEP)) and bool(
        answers.get(survey.COUNTRY_STEP)
    )


async def _onboarding_gate(
    message: Message, user: User, state: FSMContext, answers: dict
) -> bool:
    """Ask the missing onboarding question (language, then country) and
    report that the survey must not be shown yet."""
    if not answers.get(survey.LANGUAGE_STEP):
        await state.set_state(OnboardingStates.language)
        await prompt_language(message)
        return True
    if not answers.get(survey.COUNTRY_STEP):
        # The language is known but the country is not (the person restarted
        # the bot between the two questions): the country list opens at once.
        from app.bot.handlers import CountrySelection, prompt_country

        await state.set_state(CountrySelection.waiting_country)
        await prompt_country(message, user.locale)
        return True
    return False


async def prompt_language(message: Message) -> None:
    """D-075: the language question. The wording is one line for both
    locales (the person's language is not known yet); the two buttons are
    readable in either language."""
    rows = [[survey.t("ru", "language_ru"), survey.t("en", "language_en")]]
    await message.answer(
        survey.t("ru", "q_language"),
        reply_markup=ReplyKeyboardMarkup(
            keyboard=[
                [KeyboardButton(text=btn) for btn in row] for row in rows
            ],
            resize_keyboard=True,
        ),
    )


@router.message(StateFilter(OnboardingStates.language))
async def on_onboarding_language(message: Message, state: FSMContext) -> None:
    """A language button on the onboarding screen: the locale is applied
    (profile) and stored in the survey answers (the onboarding marker),
    then the country list opens."""
    if message.from_user is None or message.text is None:
        return
    user = await _resolve_user(message.from_user.id)
    if user is None:
        await state.set_state(None)
        return
    wanted = plain(message.text).lower()
    new_locale = {
        survey.t("ru", "language_ru").lower(): "ru",
        survey.t("en", "language_en").lower(): "en",
        "ru": "ru",
        "русский": "ru",
        "en": "en",
        "english": "en",
    }.get(wanted)
    if new_locale is None:
        await prompt_language(message)
        return
    session_factory = get_session_factory()
    async with session_factory() as session:
        await change_language(session, user.id, new_locale)
        row = await survey_service.start_survey(session, user.id)
        await survey_service.save_picks(
            session, row, survey.LANGUAGE_STEP, [new_locale], done=False
        )
    user.locale = new_locale
    async with session_factory() as session:
        row = await survey_service.get_survey(session, user.id)
        answers = dict((row.answers if row else None) or {})
    if answers.get(survey.COUNTRY_STEP):
        # The country is already chosen (the person picked it before the
        # language — e.g. through the «Сменить страну» button): do not ask
        # it a second time (review P3 on D-075).
        await resume(message, user, state)
        return
    from app.bot.handlers import CountrySelection, prompt_country

    await state.set_state(CountrySelection.waiting_country)
    await prompt_country(message, new_locale)


async def _advance(message: Message, user: User, state: FSMContext) -> None:
    """After an answer: the next question or the result screen."""
    session_factory = get_session_factory()
    async with session_factory() as session:
        row = await survey_service.get_survey(session, user.id)
        if row is None:
            row = await survey_service.start_survey(session, user.id)
        row = await survey_service.move_on(session, row)
        finished = row.step == survey.RESULT
        if finished:
            row = await survey_service.complete(session, row)
        step_code, answers = row.step, dict(row.answers or {})
    if finished:
        await state.set_state(None)
        await send_result(message, user.locale)
        return
    await prompt_step(message, user.locale, step_code, answers)


async def _show_booking_screen(
    message: Message, locale: str, stage: str, data: dict
) -> None:
    today = date.today()
    if stage == SurveyStates.day:
        labels = [
            survey.day_label(today + timedelta(days=offset), locale)
            for offset in range(1, survey.CONSULTATION_DAYS + 1)
        ]
        question = survey.t(locale, "q_day")
    elif stage == SurveyStates.clock:
        labels = [f"{hour:02d}:00" for hour in survey.CONSULTATION_HOURS]
        question = survey.t(locale, "q_clock")
    else:
        labels = [survey.zone_label(value, locale) for value in survey.UTC_OFFSETS]
        question = survey.t(locale, "q_zone")
    per_row = 3
    rows = [labels[i : i + per_row] for i in range(0, len(labels), per_row)]
    if stage == SurveyStates.zone:
        rows = [[label] for label in labels]  # a zone with its cities takes a row
    await message.answer(question, reply_markup=keyboard(rows, locale, back=True))


# ---------- survey answers ----------

@router.message(SurveyStates.step)
async def on_survey_step(message: Message, state: FSMContext) -> None:
    """One pressed button inside the survey: an option (single choice —
    stored and the survey moves on; multi-select — the pick is toggled) or
    «Далее» (the multi-select answer is confirmed)."""
    if message.from_user is None or message.text is None:
        return
    user = await _resolve_user(message.from_user.id)
    if user is None:
        await state.set_state(None)
        return
    locale = user.locale
    label = message.text.strip()
    session_factory = get_session_factory()
    async with session_factory() as session:
        row = await survey_service.start_survey(session, user.id)
        step_code, answers = row.step, dict(row.answers or {})
    if step_code == survey.RESULT:
        await resume(message, user, state)
        return
    if not _onboarding_done(answers):
        # D-075: the language and the country come before any survey
        # question (a person whose dialog memory was lost mid-onboarding
        # must not answer the value question first).
        if await _onboarding_gate(message, user, state, answers):
            return
    step = survey.STEPS[step_code]
    options = survey.step_options(step, answers)
    picks = list(answers.get(step_code) or [])

    if step.multi and plain(label) == plain(survey.t(locale, "next")):
        error = survey.pick_error(step, picks)
        if error:
            await prompt_step(
                message, locale, step_code, answers, prefix=survey.t(locale, error)
            )
            return
        await _advance(message, user, state)
        return

    option = survey.option_by_label(options, label)
    if option is None:
        # Left in the log on purpose: an unrecognised button must be
        # traceable from the bot's log (owner's report 09.12.2026).
        logger.info("Survey: text is not an option (step %s): %r", step_code, label)
        await prompt_step(
            message,
            locale,
            step_code,
            answers,
            prefix=survey.t(
                locale,
                "already_answered"
                if _is_stored_answer(step_code, answers, label)
                else "pick_one",
            ),
        )
        return
    if not step.multi:
        if step_code == "continent" and option.code not in survey.READY_CONTINENTS:
            # A stub continent (owner's decision): the tours are coming
            # soon — the choice of a continent is offered again.
            await prompt_step(
                message,
                locale,
                step_code,
                answers,
                prefix=survey.t(locale, "continent_soon"),
            )
            return
        async with session_factory() as session:
            row = await survey_service.get_survey(session, user.id)
            await survey_service.save_picks(session, row, step_code, [option.code])
            if step_code == survey.FIRST:
                await survey_service.declare_branch_interest(
                    session, user.id, option.code
                )
        await _advance(message, user, state)
        return

    # Multi-select: a new option is added to the picks; «Далее» confirms
    # them. A repeated press on an option that is already chosen confirms
    # the answer as well (owner, 09.12.2026): the person is not kept
    # waiting for another choice.
    if option.code in picks:
        await _advance(message, user, state)
        return
    picks.append(option.code)
    error = survey.pick_error(step, picks)
    if error:
        # The limit is reached: the pick is not stored, the question stays.
        await prompt_step(
            message, locale, step_code, answers, prefix=survey.t(locale, error)
        )
        return
    async with session_factory() as session:
        row = await survey_service.get_survey(session, user.id)
        await survey_service.save_picks(session, row, step_code, picks, done=False)
    answers[step_code] = picks
    chosen = ", ".join(o.label(locale) for o in options if o.code in picks)
    await prompt_step(
        message,
        locale,
        step_code,
        answers,
        prefix=f"{survey.t(locale, 'chosen')} {chosen}",
    )


# ---------- booking a Zoom consultation (day → time → time zone) ----------

@router.callback_query(F.data == _CALLBACK_CONSULT)
async def on_consult_pressed(callback: CallbackQuery, state: FSMContext) -> None:
    """«Готов(а) к персональной консультации в Zoom» on the result screen."""
    if callback.from_user is None or callback.message is None:
        await callback.answer()
        return
    user = await _resolve_user(callback.from_user.id)
    if user is None:
        await callback.answer()
        return
    # D-069: the person came back to the bot — the channel membership is
    # checked at once (it also runs in the background every minute).
    from app.bot.channel_check import verify_channel_subscription

    try:
        if callback.bot is not None:
            await verify_channel_subscription(
                callback.bot, get_session_factory(), user.id
            )
    except Exception:  # noqa: BLE001 — never block the booking on it
        logger.exception("Channel check before the booking failed")
    await state.set_data({})
    await state.set_state(SurveyStates.day)
    await callback.answer()
    await _show_booking_screen(callback.message, user.locale, SurveyStates.day, {})


# StateFilter takes ANY of the states; several State objects as separate
# filters would mean ALL of them at once — and never match.
@router.callback_query(F.data == _CALLBACK_LEARN)
async def on_learn_more_pressed(callback: CallbackQuery, state: FSMContext) -> None:
    """«Изучить подробности» on the result screen: the press is stored
    (D-068 — it makes the person a «Подписался на канал» lead) and the
    channel link is sent."""
    if callback.from_user is None or callback.message is None:
        await callback.answer()
        return
    user = await _resolve_user(callback.from_user.id)
    if user is None:
        await callback.answer()
        return
    session_factory = get_session_factory()
    async with session_factory() as session:
        row = await survey_service.start_survey(session, user.id)
        await survey_service.mark_channel_opened(session, row)
        try:
            await ensure_pool_lead(session, user.id)
            await session.commit()
        except Exception:  # noqa: BLE001 — the lead must never cost the person the link
            await session.rollback()
    await callback.answer()
    handle = await _public_channel_handle(user.locale)
    if handle is None:
        return
    await callback.message.answer(
        survey.t(user.locale, "channel_link"),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=survey.t(user.locale, "open_channel"),
                        url=f"https://t.me/{handle[1:]}",
                    )
                ]
            ]
        ),
    )


@router.message(StateFilter(SurveyStates.day, SurveyStates.clock, SurveyStates.zone))
async def on_booking_step(message: Message, state: FSMContext) -> None:
    """A pressed day / time / time zone. The moment is stored as the
    CLIENT's local time; the staff gets an organizer task with the date,
    the time and the client's UTC offset."""
    if message.from_user is None or message.text is None:
        return
    user = await _resolve_user(message.from_user.id)
    if user is None:
        await state.set_state(None)
        return
    locale = user.locale
    stage = await state.get_state()
    data = await state.get_data()
    label = message.text.strip()
    today = date.today()

    if stage == SurveyStates.day:
        days = [
            today + timedelta(days=offset)
            for offset in range(1, survey.CONSULTATION_DAYS + 1)
        ]
        day = next(
            (d for d in days if survey.day_label(d, locale) == label
              or survey.day_label(d, "en" if locale == "ru" else "ru") == label),
            None,
        )
        if day is None:
            await _show_booking_screen(message, locale, stage, data)
            return
        await state.set_data({"day": day.isoformat()})
        await state.set_state(SurveyStates.clock)
        await _show_booking_screen(message, locale, SurveyStates.clock, {})
        return

    if stage == SurveyStates.clock:
        clocks = [f"{hour:02d}:00" for hour in survey.CONSULTATION_HOURS]
        if label not in clocks:
            await _show_booking_screen(message, locale, stage, data)
            return
        await state.update_data(clock=label)
        await state.set_state(SurveyStates.zone)
        await _show_booking_screen(message, locale, SurveyStates.zone, {})
        return

    utc_offset = survey.zone_by_label(label)
    if utc_offset is None:
        await _show_booking_screen(message, locale, stage, data)
        return
    day = date.fromisoformat(data["day"])
    hour, minute = (int(part) for part in data["clock"].split(":"))
    session_factory = get_session_factory()
    try:
        async with session_factory() as session:
            await survey_service.book_consultation(
                session, user.id, day, time(hour, minute), utc_offset
            )
    except Exception:  # noqa: BLE001 — the person must get an answer, not silence
        logger.exception("Could not book a Zoom consultation")
        await state.set_state(None)
        await message.answer(text(locale, "error"), reply_markup=base_keyboard(locale))
        return
    await state.set_state(None)
    await message.answer(
        survey.t(
            locale,
            "booked",
            day=survey.day_label(day, locale),
            clock=data["clock"],
            offset=survey.zone_label(utc_offset, locale),
        ),
        reply_markup=base_keyboard(locale),
    )
    await send_result(message, locale)


# ---------- the two bottom buttons, on every screen ----------

@router.message(StateFilter(None), F.text & ~F.text.startswith("/"))
async def on_text_without_state(message: Message, state: FSMContext) -> None:
    """The dialog memory lives in the bot process: after its restart a
    person in the middle of the survey has no screen state, and a pressed
    button used to fall through to the general «I only understand menu
    buttons» reply — the buttons vanished (owner's report 09.12.2026).
    The answers are in the database: the current question is shown again
    instead. Anything else is left to the general free-text handler."""
    if message.from_user is None:
        raise SkipHandler
    user = await _resolve_user(message.from_user.id)
    if user is None:
        raise SkipHandler
    session_factory = get_session_factory()
    async with session_factory() as session:
        row = await survey_service.get_survey(session, user.id)
    if row is None or row.step == survey.RESULT:
        raise SkipHandler
    await state.set_state(SurveyStates.step)
    await on_survey_step(message, state)


@router.message(_is_one_of(_BACK_LABELS))
async def on_back_pressed(message: Message, state: FSMContext) -> None:
    """«Назад»: one step back. In the survey — to the previous question
    (the answers are kept); while booking a consultation — to the previous
    booking screen, and from the first one back to the result screen."""
    if message.from_user is None:
        return
    user = await _resolve_user(message.from_user.id)
    if user is None:
        return
    locale = user.locale
    stage = await state.get_state()
    if stage in _BOOKING_STATES:
        if stage == SurveyStates.clock:
            await state.set_state(SurveyStates.day)
            await _show_booking_screen(message, locale, SurveyStates.day, {})
        elif stage == SurveyStates.zone:
            await state.set_state(SurveyStates.clock)
            await _show_booking_screen(message, locale, SurveyStates.clock, await state.get_data())
        else:
            await state.set_state(None)
            await send_result(message, locale)
        return
    session_factory = get_session_factory()
    async with session_factory() as session:
        row = await survey_service.start_survey(session, user.id)
        answers = dict(row.answers or {})
        if not _onboarding_done(answers):
            # D-075 (review P2): «Назад» typed manually during the
            # onboarding must not leave it.
            await _onboarding_gate(message, user, state, answers)
            return
        row = await survey_service.go_back(session, row)
        step_code, answers = row.step, dict(row.answers or {})
    if step_code == survey.RESULT:
        await state.set_state(None)
        await send_result(message, locale)
        return
    await state.set_state(SurveyStates.step)
    await prompt_step(message, locale, step_code, answers)


@router.message(_is_one_of(_HOME_LABELS))
async def on_home_pressed(message: Message, state: FSMContext) -> None:
    """«На главную»: back to the first question (with the language and the
    country buttons again). The answers are kept — the first screen
    returns the person to where they were unless they answer it anew."""
    if message.from_user is None:
        return
    user = await _resolve_user(message.from_user.id)
    if user is None:
        return
    session_factory = get_session_factory()
    async with session_factory() as session:
        row = await survey_service.start_survey(session, user.id)
        answers = dict(row.answers or {})
        if not _onboarding_done(answers):
            # D-075 (review P2): «На главную» is visible on the country
            # keyboard during the onboarding — it must not open the value
            # question before both markers exist.
            await _onboarding_gate(message, user, state, answers)
            return
        row = await survey_service.go_first(session, row)
        answers = dict(row.answers or {})
    await state.set_state(SurveyStates.step)
    await prompt_step(message, user.locale, survey.FIRST, answers)


@router.message(_is_one_of(_LANGUAGE_LABELS))
async def on_language_pressed(message: Message, state: FSMContext) -> None:
    """«RU / EN»: switch the language and show the same screen again in it
    (the answers are language-independent codes)."""
    if message.from_user is None:
        return
    user = await _resolve_user(message.from_user.id)
    if user is None:
        return
    new_locale = "en" if user.locale == "ru" else "ru"
    session_factory = get_session_factory()
    async with session_factory() as session:
        await change_language(session, user.id, new_locale)
    user.locale = new_locale
    stage = await state.get_state()
    if stage == SurveyStates.step:
        await resume(message, user, state)
        return
    if stage in _BOOKING_STATES:
        await _show_booking_screen(message, new_locale, stage, await state.get_data())
        return
    if stage == "CountrySelection:waiting_country":
        from app.bot.handlers import prompt_country

        await prompt_country(message, new_locale)
        return
    session_factory = get_session_factory()
    async with session_factory() as session:
        row = await survey_service.get_survey(session, user.id)
    if row is not None and not _onboarding_done(dict(row.answers or {})):
        # D-075 (review P2): «RU / EN» typed while the onboarding is not
        # finished — the onboarding continues in the new language instead
        # of a bare confirmation that would drop the person out of it.
        await resume(message, user, state)
        return
    await message.answer(
        text(new_locale, "language_changed"), reply_markup=base_keyboard(new_locale)
    )


@router.message(_is_one_of(_COUNTRY_LABELS))
async def on_country_pressed(message: Message, state: FSMContext) -> None:
    """The country button: the country list (the general bot router
    resolves the pressed country and then returns to the survey)."""
    if message.from_user is None:
        return
    user = await _resolve_user(message.from_user.id)
    if user is None:
        return
    # Imported here: the general router imports this module the same way.
    from app.bot.handlers import CountrySelection, prompt_country

    await state.set_state(CountrySelection.waiting_country)
    await prompt_country(message, user.locale)


# The service buttons must be matched BEFORE the current question: the
# question handler takes any text while the person is on a survey screen,
# so «Сменить страну», «RU / EN», «На главную» and «Назад» would be read as
# an unknown answer (owner's report 09.12.2026). Handlers are checked in
# the order they are registered — these go first.
_SERVICE_HANDLERS = (
    on_language_pressed,
    on_country_pressed,
    on_home_pressed,
    on_back_pressed,
)
router.message.handlers = [
    handler
    for handler in router.message.handlers
    if getattr(handler, "callback", None) in _SERVICE_HANDLERS
] + [
    handler
    for handler in router.message.handlers
    if getattr(handler, "callback", None) not in _SERVICE_HANDLERS
]
