"""Router-bot Telegram handlers (MVP-004/005) — thin wrappers.

All business logic lives in ``app.bot.services``; these handlers only
parse Telegram updates, call the services and render texts/keyboards
(ROUTER_BOT_SPEC.md). Scenario buttons fix the declared intent
(self-declaration, source='bot') and answer with neutral informational
placeholders. Free text runs through the IntentEngine: a confident match
becomes a QUESTION to the user (the engine only proposes, AI_GUARDRAILS.md),
a low-confidence match gets a neutral menu hint — nothing is ever fixed
without an explicit user choice.

Requires aiogram (never imported by the Telegram-free service tests).
"""

import logging
from typing import Optional

from aiogram import F, Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    ErrorEvent,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import services, survey, survey_service
from app.bot.services import CountrySelectionError
from app.bot.texts import MENU_LABELS, text
from app.core.config import get_settings
from app.core.db import get_session_factory
from app.models.geo import Country
from app.models.identity import TelegramAccount, User
from app.services.intents import get_intent_or_none, intent_display_name, list_intents

router = Router(name="router_bot")

logger = logging.getLogger("tgi.bot")

# Menu labels of BOTH languages resolve to the same action, so the old
# keyboard still works right after a locale switch.
_ACTION_BY_LABEL: dict[str, str] = {
    label: action
    for action, labels in MENU_LABELS.items()
    for label in labels.values()
}

# callback_data vocabularies (MVP-005): "intent:<action>:<ai_result_id>:"
# "<intent_code>[:<proposed_code|none>]" — self-contained so a proposal
# survives an FSM restart (MemoryStorage loses state, buttons keep working).
_CALLBACK_CONFIRM = "intent:confirm:"
_CALLBACK_MANUAL = "intent:manual:"
_CALLBACK_PICK = "intent:pick:"


class CountrySelection(StatesGroup):
    waiting_country = State()


class IntentProposal(StatesGroup):
    """A pending AI proposal awaiting the user's yes / manual answer."""

    waiting_confirmation = State()


def base_keyboard(locale: str) -> ReplyKeyboardMarkup:
    """The two bottom buttons (D-066): «RU / EN» and the country."""
    from app.bot.survey_handlers import base_keyboard as build

    return build(locale)


async def _load_selectable_countries() -> list[Country]:
    """All countries except promotion_status='disabled' (D-004)."""
    session_factory = get_session_factory()
    async with session_factory() as session:
        return list(
            (
                await session.execute(
                    select(Country)
                    .where(Country.promotion_status != "disabled")
                    .order_by(Country.name_en)
                )
            )
            .scalars()
            .all()
        )


def _country_by_label(
    countries: list[Country], label: str, locale: str
) -> Optional[Country]:
    for country in countries:
        if (country.name_ru if locale == "ru" else country.name_en) == label:
            return country
    # The other language is accepted too (mixed-language keyboards).
    for country in countries:
        if label in (country.name_ru, country.name_en):
            return country
    return None


def parse_intent_callback(
    data: str, action: str
) -> Optional[tuple[int, str, Optional[str]]]:
    """Parse "intent:<action>:<ai_result_id>:<code>[:<proposed|none>]".
    Pure function — unit-testable. Returns (ai_result_id, code, proposed).

    The ``proposed`` echo is parsed for keyboard-format stability only —
    the server re-reads the proposal from ai_results.output_json and
    never compares against this user-controlled value (review MVP-005a).
    """
    parts = data.split(":")
    if len(parts) not in (4, 5) or parts[0] != "intent" or parts[1] != action:
        return None
    try:
        ai_result_id = int(parts[2])
    except ValueError:
        return None
    proposed = parts[4] if len(parts) == 5 and parts[4] != "none" else None
    return ai_result_id, parts[3], proposed


async def _intent_manual_keyboard(
    session: AsyncSession,
    ai_result_id: int,
    proposed_code: Optional[str],
    locale: str,
) -> InlineKeyboardMarkup:
    """Inline keyboard with all five reference intents (localized names)."""
    intents_list = await list_intents(session)
    rows = [
        [
            InlineKeyboardButton(
                text=intent_display_name(intent, locale),
                callback_data=(
                    f"{_CALLBACK_PICK}{ai_result_id}:{intent.code}:"
                    f"{proposed_code or 'none'}"
                ),
            )
        ]
        for intent in intents_list
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _resolve_bot_user(telegram_user_id: int) -> Optional[User]:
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


def _country_keyboard(locale: str, countries: list[Country]) -> ReplyKeyboardMarkup:
    """Localized country buttons, 3 per row (D-004 reference list), above
    the two bottom buttons."""
    from app.bot.survey_handlers import keyboard

    names = sorted(c.name_ru if locale == "ru" else c.name_en for c in countries)
    rows = [names[i : i + 3] for i in range(0, len(names), 3)]
    return keyboard(rows, locale)


async def prompt_country(message: Message, locale: str) -> None:
    countries = await _load_selectable_countries()
    await message.answer(
        text(locale, "country_select"),
        reply_markup=_country_keyboard(locale, countries),
    )


async def _apply_country_choice(
    message: Message, state: FSMContext, user: User, label: str
) -> None:
    """Resolve the pressed label to a country and persist it (D-004)."""
    from app.bot import survey_handlers

    locale = user.locale
    countries = await _load_selectable_countries()
    country = _country_by_label(countries, label.strip(), locale)
    if country is None:
        await message.answer(
            text(locale, "country_not_found"),
            reply_markup=_country_keyboard(locale, countries),
        )
        return
    session_factory = get_session_factory()
    async with session_factory() as session:
        try:
            saved = await services.set_country(session, user.id, country.code)
        except CountrySelectionError:
            await message.answer(
                text(locale, "country_unavailable"),
                reply_markup=_country_keyboard(locale, countries),
            )
            return
        # D-075: the country answer is the second half of the onboarding
        # marker in the survey row (the profile keeps the authoritative
        # country_code for the Geo analytics).
        row = await survey_service.get_survey(session, user.id)
        if row is None:
            row = await survey_service.start_survey(session, user.id)
        await survey_service.save_picks(
            session, row, survey.COUNTRY_STEP, [country.code], done=False
        )
    display = saved.name_ru if locale == "ru" else saved.name_en
    await message.answer(text(locale, "country_changed", country=display))
    # D-066: back to the survey — the stored answer says where to continue.
    await survey_handlers.resume(message, user, state)


@router.message(CommandStart())
async def cmd_start(
    message: Message, command: CommandObject, state: FSMContext
) -> None:
    if message.from_user is None:
        return
    payload = (command.args or "").strip() or None
    session_factory = get_session_factory()
    async with session_factory() as session:
        result = await services.handle_start(
            session,
            telegram_user_id=message.from_user.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
            last_name=message.from_user.last_name,
            language_code=message.from_user.language_code,
            payload_code=payload,
        )
    locale = result.language
    if result.is_new:
        # The owner's greeting (D-051), then the survey (D-066) — the
        # survey replaced the main menu.
        await message.answer(text(locale, "first_touch_greeting"))
    # A returning person continues from the stored answer, or sees the
    # result screen again: nobody is asked the same question twice.
    from app.bot import survey_handlers

    await survey_handlers.resume(message, result.user, state)


@router.message(CountrySelection.waiting_country)
async def on_country_chosen(message: Message, state: FSMContext) -> None:
    """Resolve a pressed country button through set_country (D-004 rules)."""
    if message.from_user is None or message.text is None:
        return
    user = await _resolve_bot_user(message.from_user.id)
    if user is None:
        await state.set_state(None)
        return
    await _apply_country_choice(message, state, user, message.text)


@router.message(F.text & ~F.text.startswith("/"))
async def on_free_text(message: Message, state: FSMContext) -> None:
    """Free-text fallback (MVP-005): classify + journal (ТЗ §4.12).

    Confidence >= threshold → the engine's suggestion becomes a question
    with [Да | Выбрать самому] inline buttons; the FSM holds the pending
    proposal (a restart loses the marker — the buttons keep working,
    callback data is self-contained). Lower confidence / no match → a
    neutral menu hint, NOTHING proposed, NO intent fixed. A new text
    message supersedes a pending proposal (its state marker is cleared).
    """
    if message.from_user is None or message.text is None:
        return
    user = await _resolve_bot_user(message.from_user.id)
    if user is None:
        return
    locale = user.locale
    user_id = user.id
    await state.set_state(None)
    await state.update_data(intent_proposal=None, ai_result_id=None)

    session_factory = get_session_factory()
    async with session_factory() as session:
        classification = await services.classify_message(
            session, user_id=user_id, message_text=message.text, language=locale
        )
    if not classification.proposed:
        await message.answer(
            text(locale, "free_text_hint"), reply_markup=base_keyboard(locale)
        )
        return

    display = (
        classification.name_ru if locale == "ru" else classification.name_en
    ) or classification.intent_code
    await state.set_state(IntentProposal.waiting_confirmation)
    await state.update_data(
        intent_proposal=classification.intent_code,
        ai_result_id=classification.ai_result_id,
    )
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=text(locale, "intent_proposal_yes"),
                    callback_data=(
                        f"{_CALLBACK_CONFIRM}{classification.ai_result_id}:"
                        f"{classification.intent_code}"
                    ),
                ),
                InlineKeyboardButton(
                    text=text(locale, "intent_proposal_manual"),
                    callback_data=(
                        f"{_CALLBACK_MANUAL}{classification.ai_result_id}:"
                        f"{classification.intent_code}"
                    ),
                ),
            ]
        ]
    )
    await message.answer(
        text(locale, "intent_proposal", intent=display), reply_markup=keyboard
    )


@router.callback_query(F.data.startswith(_CALLBACK_CONFIRM))
async def on_intent_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    """User accepted the proposal → fix intent (source='bot') + 'confirmed'.

    A refused answer (foreign or already-answered ai_results row — the
    service returns None) leaves the message text unchanged: only the
    callback is dismissed."""
    if callback.data is None or callback.from_user is None:
        return
    parsed = parse_intent_callback(callback.data, "confirm")
    if parsed is None:
        await callback.answer()
        return
    ai_result_id, intent_code, _ = parsed
    user = await _resolve_bot_user(callback.from_user.id)
    if user is None:
        await callback.answer()
        return
    locale = user.locale
    session_factory = get_session_factory()
    async with session_factory() as session:
        review = await services.confirm_proposed_intent(
            session, user.id, intent_code, ai_result_id
        )
        if review is not None:
            try:
                await services.ensure_pool_lead(session, user.id)  # D-057
                await session.commit()
            except Exception:  # noqa: BLE001 — the lead must never cost the user their reply
                await session.rollback()
        intent = await get_intent_or_none(session, intent_code)
    await state.set_state(None)
    if review is None:
        await callback.answer()
        return
    display = intent_display_name(intent, locale) if intent else intent_code
    if callback.message is not None:
        await callback.message.edit_text(text(locale, "intent_saved", intent=display))
    await callback.answer()


@router.callback_query(F.data.startswith(_CALLBACK_MANUAL))
async def on_intent_manual(callback: CallbackQuery) -> None:
    """User declined to answer the proposal directly → show the manual
    intent keyboard (all five, from the reference)."""
    if callback.data is None or callback.from_user is None:
        return
    parsed = parse_intent_callback(callback.data, "manual")
    if parsed is None:
        await callback.answer()
        return
    ai_result_id, proposed_code, _ = parsed
    user = await _resolve_bot_user(callback.from_user.id)
    if user is None:
        await callback.answer()
        return
    locale = user.locale
    session_factory = get_session_factory()
    async with session_factory() as session:
        keyboard = await _intent_manual_keyboard(
            session, ai_result_id, proposed_code, locale
        )
    if callback.message is not None:
        await callback.message.edit_text(
            text(locale, "intent_pick_prompt"), reply_markup=keyboard
        )
    await callback.answer()


@router.callback_query(F.data.startswith(_CALLBACK_PICK))
async def on_intent_pick(callback: CallbackQuery, state: FSMContext) -> None:
    """Manual choice: fix the picked intent (source='bot'); the journaled
    proposal becomes 'confirmed' (same intent as the server-side journal)
    or 'corrected' (another). The ``proposed`` part of callback_data is
    NOT compared — it is user-controlled (review MVP-005a). A refused
    review (foreign / already-answered row) leaves the text unchanged."""
    if callback.data is None or callback.from_user is None:
        return
    parsed = parse_intent_callback(callback.data, "pick")
    if parsed is None:
        await callback.answer()
        return
    ai_result_id, intent_code, _ = parsed
    user = await _resolve_bot_user(callback.from_user.id)
    if user is None:
        await callback.answer()
        return
    locale = user.locale
    session_factory = get_session_factory()
    async with session_factory() as session:
        review = await services.choose_intent_manually(
            session,
            user.id,
            intent_code,
            ai_result_id=ai_result_id,
        )
        intent = await get_intent_or_none(session, intent_code)
    await state.set_state(None)
    if ai_result_id is not None and review is None:
        await callback.answer()
        return
    display = intent_display_name(intent, locale) if intent else intent_code
    if callback.message is not None:
        await callback.message.edit_text(text(locale, "intent_saved", intent=display))
    await callback.answer()


def error_reply_text(locale: str) -> str:
    """Localized generic error reply (pure function — unit-testable)."""
    return text(locale, "error")


@router.errors()
async def on_unexpected_error(event: ErrorEvent) -> bool:
    """Global safety net (review MVP-004a): an unexpected exception in any
    handler is logged and answered with the localized ``error`` text.

    The user is resolved by telegram id where possible (unknown users get
    the English text). Failures inside the reply path itself are only
    logged — an error handler must never raise. Returns True to stop
    propagation after handling.
    """
    logger.exception(
        "Unhandled exception while processing an update",
        exc_info=event.exception,
    )
    message = event.update.message
    locale = "en"
    if message is not None and message.from_user is not None:
        try:
            user = await _resolve_bot_user(message.from_user.id)
            if user is not None:
                locale = user.locale
        except Exception:  # noqa: BLE001 — reply path must not depend on it
            logger.exception("Could not resolve the bot user for an error reply")
    if message is not None:
        try:
            await message.answer(error_reply_text(locale))
        except Exception:  # noqa: BLE001 — Telegram failures are logged only
            logger.exception("Could not deliver the localized error reply")
    return True
