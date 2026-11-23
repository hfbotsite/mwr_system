"""Router-bot business logic (MVP-004) — Telegram-free on purpose.

Every function here is a pure async DB-level service so the whole
/ start registration flow, lead routing (D-015a), country/language
management and the notification outbox are testable without Telegram.
``handlers.py`` stays thin: it maps Telegram updates onto these functions
(ROUTER_BOT_SPEC.md).

Invariants honoured here (AGENTS.md):

* one person — one primary record: a repeated /start returns the SAME
  user (context restored), never a duplicate;
* D-015a lead routing: partner share link → Personal lead owned by the
  referrer; user/system link → Central pool; an EXISTING user never gets
  a new lead from a later link (only a touch event);
* registration/membership confirmation is NOT done here (invariant 8);
* intents (MVP-005) are fixed ONLY by explicit user choice: a menu
  button press or an accepted AI proposal — the engine only proposes
  (AI_GUARDRAILS.md), and NO funnel-stage qualification happens (D-010
  open); every engine call is journaled to ai_results (ТЗ §4.12).
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Awaitable, Callable, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.texts import text
from app.models.audience import Intent
from app.models.crm import Lead
from app.models.geo import Country
from app.models.identity import TelegramAccount, User
from app.models.marketing import ShareLink, TouchEvent
from app.models.operations import Notification
from app.models.registration import Consultation
from app.services.intent_engine import (
    PROPOSAL_CONFIDENCE_THRESHOLD,
    IntentSuggestion,
    classify_and_log,
    get_intent_engine,
)
from app.services.intents import (
    get_reviewable_ai_result,
    proposed_intent_code_from_output,
    set_ai_result_review,
    set_user_intent,
)
from app.services.registration import build_registration_summary

SUPPORTED_LOCALES = ("ru", "en")
CONSULTATION_VIA_BOT_SUMMARY = "requested via bot"

# Menu scenario → the intent its button declares (self-declaration).
# 'consultation' additionally records personal_consultation; language /
# country / my_status fix no intent.
MENU_ACTION_INTENTS: dict[str, str] = {
    "travel": "travel_user",
    "membership": "club_membership",
    "income": "passive_income",
    "consultation": "personal_consultation",
}


class CountrySelectionError(Exception):
    """The requested country cannot be selected (bot-level 422 analogue).

    ``reason``: 'not_found' (unknown code) or 'disabled'
    (promotion_status='disabled' — COUNTRY_MANAGEMENT.md, D-004).
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


@dataclass
class StartResult:
    """What the /start handler needs to greet the user."""

    user: User
    is_new: bool
    share_link: Optional[ShareLink]
    language: str
    need_country_selection: bool
    lead_created: bool


def locale_from_telegram(language_code: Optional[str]) -> str:
    """Telegram ``ru``/``ru-RU`` → 'ru'; everything else → 'en'."""
    return "ru" if (language_code or "").split("-")[0].lower() == "ru" else "en"


async def _find_active_share_link(
    session: AsyncSession, payload_code: Optional[str]
) -> Optional[ShareLink]:
    """The link behind a /start payload; inactive/unknown → None (direct)."""
    if not payload_code:
        return None
    link = (
        await session.execute(
            select(ShareLink).where(ShareLink.code == payload_code.strip())
        )
    ).scalar_one_or_none()
    if link is None or not link.is_active:
        return None
    return link


async def handle_start(
    session: AsyncSession,
    telegram_user_id: int,
    username: Optional[str] = None,
    first_name: Optional[str] = None,
    last_name: Optional[str] = None,
    language_code: Optional[str] = None,
    payload_code: Optional[str] = None,
) -> StartResult:
    """Process /start: find-or-create the user, record the touch, route
    the lead (D-015a).

    A valid share link records a TouchEvent ALWAYS (new and existing
    users alike — a touch is a fact); leads are created only for NEW
    users. An inactive/unknown payload is treated as direct: no touch,
    no lead, no error to the user.

    Race safety: if a parallel transaction creates the same
    ``telegram_user_id`` between our find and our create (unique
    constraint), the commit raises IntegrityError — we roll back and
    retry find-or-create ONCE, returning the existing user instead of
    surfacing an error to the user.
    """
    try:
        return await _handle_start_once(
            session,
            telegram_user_id=telegram_user_id,
            username=username,
            first_name=first_name,
            last_name=last_name,
            language_code=language_code,
            payload_code=payload_code,
        )
    except IntegrityError:
        await session.rollback()
        return await _handle_start_once(
            session,
            telegram_user_id=telegram_user_id,
            username=username,
            first_name=first_name,
            last_name=last_name,
            language_code=language_code,
            payload_code=payload_code,
        )


async def _handle_start_once(
    session: AsyncSession,
    telegram_user_id: int,
    username: Optional[str] = None,
    first_name: Optional[str] = None,
    last_name: Optional[str] = None,
    language_code: Optional[str] = None,
    payload_code: Optional[str] = None,
) -> StartResult:
    account = (
        await session.execute(
            select(TelegramAccount).where(
                TelegramAccount.telegram_user_id == telegram_user_id
            )
        )
    ).scalar_one_or_none()
    user: Optional[User] = None
    if account is not None:
        user = await session.get(User, account.user_id)

    share_link = await _find_active_share_link(session, payload_code)
    is_new = user is None
    lead_created = False

    if is_new:
        link_language = share_link.language if share_link is not None else None
        # Protective normalization: the API accepts only 'ru'/'en'
        # (schema Literal), but a row written directly to the DB may carry
        # any string — anything outside SUPPORTED_LOCALES falls back to
        # the Telegram locale, exactly as when the link has no language.
        locale = (
            link_language
            if link_language in SUPPORTED_LOCALES
            else locale_from_telegram(language_code)
        )
        user = User(
            email=None,
            display_name=first_name or username,
            locale=locale,
            status="active",
        )
        session.add(user)
        await session.flush()  # user.id for the account / lead / touch rows
        session.add(
            TelegramAccount(
                user_id=user.id,
                telegram_user_id=telegram_user_id,
                username=username,
                first_name=first_name,
                last_name=last_name,
                language_code=language_code,
                is_primary=True,
            )
        )

    if share_link is not None:
        session.add(
            TouchEvent(
                share_link_id=share_link.id,
                telegram_user_id=telegram_user_id,
                user_id=user.id,
                raw_payload=(payload_code or "")[:255],
                source=share_link.source,
                campaign=share_link.campaign,
                creative=share_link.creative,
                language=share_link.language,
                post=share_link.post,
                referrer_type=share_link.referrer_type,
                referrer_user_id=share_link.referrer_user_id,
            )
        )
        if is_new:
            if share_link.referrer_type == "partner":
                # D-015a: partner link → Personal lead owned by the partner.
                session.add(
                    Lead(
                        type="personal",
                        user_id=user.id,
                        assigned_user_id=share_link.referrer_user_id,
                        assigned_at=datetime.now(timezone.utc),
                        created_by=None,
                    )
                )
            else:
                # user/system link → Central pool, referrer kept as fact.
                session.add(
                    Lead(
                        type="central",
                        user_id=user.id,
                        assigned_user_id=None,
                        created_by=None,
                    )
                )
            lead_created = True

    await session.commit()
    assert user is not None  # created above when is_new
    return StartResult(
        user=user,
        is_new=is_new,
        share_link=share_link,
        language=user.locale,
        need_country_selection=user.country_code is None,
        lead_created=lead_created,
    )


async def set_country(session: AsyncSession, user_id: int, code: str) -> Country:
    """Validate and store the user's country (bot 422-analogue on refusal).

    The code must exist in the countries reference and must not be
    'disabled' (COUNTRY_MANAGEMENT.md, D-004).
    """
    normalized = (code or "").strip().upper()
    country = (
        await session.execute(select(Country).where(Country.code == normalized))
    ).scalar_one_or_none()
    if country is None:
        raise CountrySelectionError("not_found")
    if country.promotion_status == "disabled":
        raise CountrySelectionError("disabled")
    user = await session.get(User, user_id)
    if user is None:
        raise ValueError("user not found")
    user.country_code = country.code
    await session.commit()
    return country


# Same rule for the initial selection (after /start) and the menu action.
change_country = set_country


async def change_language(session: AsyncSession, user_id: int, locale: str) -> User:
    """Switch the user's locale ('ru' | 'en'); the handler re-renders the menu."""
    if locale not in SUPPORTED_LOCALES:
        raise ValueError(f"unsupported locale: {locale!r}")
    user = await session.get(User, user_id)
    if user is None:
        raise ValueError("user not found")
    user.locale = locale
    await session.commit()
    return user


async def get_registration_summary(session: AsyncSession, user_id: int):
    """MVP-003 summary reused by the bot's «My status» scenario."""
    return await build_registration_summary(session, user_id)


async def request_consultation(
    session: AsyncSession, user_id: int
) -> tuple[Consultation, Notification]:
    """Record the consultation fact (ТЗ §4.7 п.3, append-only) and enqueue
    the acknowledgement notification (delivered by the bot's outbox)."""
    user = await session.get(User, user_id)
    if user is None:
        raise ValueError("user not found")
    consultation = Consultation(
        user_id=user_id,
        summary=CONSULTATION_VIA_BOT_SUMMARY,
        created_by=None,  # trusted service principal (the bot)
    )
    session.add(consultation)
    await session.flush()
    notification = Notification(
        user_id=user_id,
        text=text(user.locale, "consultation_requested"),
    )
    session.add(notification)
    await session.commit()
    return consultation, notification


Sender = Callable[[int, str], Awaitable[None]]


async def process_pending_notifications(
    session_factory: async_sessionmaker,
    sender: Sender,
    batch_size: int = 20,
) -> int:
    """Deliver pending outbox rows via ``sender``; mark sent / failed.

    ``sender(telegram_user_id, text)`` abstracts the Telegram call so
    tests run without aiogram. Rows are committed one by one: a failure
    marks only its own row ``failed`` (with a truncated error); users
    without a Telegram account fail with 'user has no telegram account'.
    Failed rows are terminal — re-delivery means enqueueing a new
    notification (TELEGRAM_INTEGRATION.md).
    """
    processed = 0
    while True:
        async with session_factory() as session:
            notifications = (
                (
                    await session.execute(
                        select(Notification)
                        .where(Notification.status == "pending")
                        .order_by(Notification.id)
                        .limit(batch_size)
                        # Row locks on PostgreSQL (review MVP-004a): two
                        # concurrent pollers never grab the same row; a
                        # locked row is skipped instead of blocking.
                        # single-writer assumption removed — safe for N
                        # instances on PG. SQLite ignores FOR UPDATE (the
                        # single-connection tests stay unaffected).
                        .with_for_update(skip_locked=True)
                    )
                )
                .scalars()
                .all()
            )
            if not notifications:
                break
            for notification in notifications:
                chat_id = await session.scalar(
                    select(TelegramAccount.telegram_user_id)
                    .where(TelegramAccount.user_id == notification.user_id)
                    .limit(1)
                )
                if chat_id is None:
                    notification.status = "failed"
                    notification.error = "user has no telegram account"
                else:
                    try:
                        await sender(chat_id, notification.text)
                    except Exception as exc:  # noqa: BLE001 — outbox must survive
                        notification.status = "failed"
                        notification.error = str(exc)[:255]
                    else:
                        notification.status = "sent"
                        notification.sent_at = datetime.now(timezone.utc)
                await session.commit()
                processed += 1
            if len(notifications) < batch_size:
                break
    return processed


# --- MVP-005: intent fixation (self-declaration) + free-text proposals ------


@dataclass
class IntentClassification:
    """What the free-text handler needs after one journaled classify call."""

    suggestion: IntentSuggestion
    ai_result_id: int
    proposed: bool  # shown to the user (confidence >= threshold)
    name_ru: Optional[str]
    name_en: Optional[str]

    @property
    def intent_code(self) -> Optional[str]:
        return self.suggestion.intent_code


async def record_menu_intent(
    session: AsyncSession, user_id: int, intent_code: str
) -> None:
    """Fix an intent from an explicit menu-button press (self-declaration,
    source='bot'). The button's own reply text is sent by the handler."""
    await set_user_intent(session, user_id, intent_code, source="bot")


async def classify_message(
    session: AsyncSession,
    *,
    user_id: int,
    message_text: str,
    language: str,
) -> IntentClassification:
    """Classify a free-text message and journal the call (ТЗ §4.12).

    A proposal is offered to the user only when the engine found an intent
    with confidence >= PROPOSAL_CONFIDENCE_THRESHOLD; the journaled row is
    then marked 'pending' until the user answers. A low-confidence result
    is journaled too, but nothing is proposed and NO intent is fixed.
    """
    engine = get_intent_engine()
    suggestion, result = await classify_and_log(
        session,
        user_id=user_id,
        text=message_text,
        language=language,
        engine=engine,
    )
    proposed = (
        suggestion.intent_code is not None
        and suggestion.confidence >= PROPOSAL_CONFIDENCE_THRESHOLD
    )
    name_ru = name_en = None
    if suggestion.intent_code is not None:
        intent = (
            await session.execute(
                select(Intent).where(Intent.code == suggestion.intent_code)
            )
        ).scalar_one_or_none()
        if intent is not None:
            name_ru, name_en = intent.name_ru, intent.name_en
    if proposed:
        result.review_status = "pending"
    await session.commit()
    return IntentClassification(
        suggestion=suggestion,
        ai_result_id=result.id,
        proposed=proposed,
        name_ru=name_ru,
        name_en=name_en,
    )


async def _resolve_review_outcome(
    session: AsyncSession, ai_result_id: int, user_id: int, intent_code: str
) -> Optional[str]:
    """Answer one journaled proposal and return the applied outcome.

    SERVER-side decision (review MVP-005a): the proposal is re-read from
    ``ai_results.output_json`` — the ``proposed`` echo in callback_data
    is user-controlled and never compared. 'confirmed' when the pressed
    code equals the journaled proposal, 'corrected' otherwise. None when
    the row must not be touched (foreign user / not intent_detection /
    already answered — set_ai_result_review refuses silently).
    """
    row = await get_reviewable_ai_result(session, ai_result_id, user_id)
    if row is None:
        return None
    proposed = proposed_intent_code_from_output(row.output_json)
    outcome = "confirmed" if proposed == intent_code else "corrected"
    applied = await set_ai_result_review(
        session, ai_result_id, outcome, user_id=user_id, commit=False
    )
    return outcome if applied is not None else None


async def confirm_proposed_intent(
    session: AsyncSession, user_id: int, intent_code: str, ai_result_id: int
) -> Optional[str]:
    """User accepted the proposal: fix the intent (source='bot' — the
    decision is the user's, not the AI's) and mark the journaled result
    'confirmed' (one transaction).

    A callback claiming a code other than the journaled proposal is NOT
    a confirmation: the pressed intent is still fixed (it remains an
    explicit user choice) and the journal row becomes 'corrected'. A
    foreign or already-answered row changes nothing in the journal —
    the self-declaration stands. Returns the applied outcome
    ('confirmed' | 'corrected') or None when refused."""
    await set_user_intent(
        session, user_id, intent_code, source="bot", commit=False
    )
    review = await _resolve_review_outcome(
        session, ai_result_id, user_id, intent_code
    )
    await session.commit()
    return review


async def choose_intent_manually(
    session: AsyncSession,
    user_id: int,
    intent_code: str,
    ai_result_id: Optional[int] = None,
) -> Optional[str]:
    """User picked an intent from the manual keyboard: fix it (source='bot')
    and review the journaled proposal — 'confirmed' when the choice equals
    the server-side journaled proposal, 'corrected' when it differs.
    Without a journaled proposal (ai_result_id None) only the intent is
    fixed. Returns the applied outcome or None (nothing journaled /
    refused)."""
    await set_user_intent(
        session, user_id, intent_code, source="bot", commit=False
    )
    review: Optional[str] = None
    if ai_result_id is not None:
        review = await _resolve_review_outcome(
            session, ai_result_id, user_id, intent_code
        )
    await session.commit()
    return review
