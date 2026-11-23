"""Intent fixation service tests (MVP-005): upsert semantics of the
current-state user_intents row, validation, review outcomes."""

import pytest
from sqlalchemy import func, select

from app.models.audience import AiResult, Intent, UserIntent
from app.models.identity import User
from app.services.intent_engine import KEYWORD_MODEL_ID, IntentSuggestion, log_intent_call
from app.services.intents import (
    InvalidIntentValueError,
    UnknownIntentError,
    intent_display_name,
    list_intents,
    list_user_intents,
    set_ai_result_review,
    set_user_intent,
)


async def make_user(session, display_name="Intent User") -> User:
    user = User(display_name=display_name, locale="ru", status="active")
    session.add(user)
    await session.flush()
    return user


async def make_ai_result(session, user_id: int) -> AiResult:
    return await log_intent_call(
        session,
        user_id=user_id,
        input_text="хочу путешествовать",
        suggestion=IntentSuggestion("travel_user", 0.67, ["путешеств"]),
        model_id=KEYWORD_MODEL_ID,
        duration_ms=1,
    )


# --- set_user_intent ---------------------------------------------------------


async def test_set_user_intent_creates_row(session) -> None:
    user = await make_user(session)
    row = await set_user_intent(session, user.id, "travel_user", source="bot")
    assert row.id is not None
    assert row.intent_id == (
        await session.execute(select(Intent).where(Intent.code == "travel_user"))
    ).scalar_one().id
    assert row.source == "bot"
    assert row.confidence is None  # bot fixation is a fact, no confidence
    assert row.created_at is not None


async def test_set_user_intent_upsert_updates_same_row(session) -> None:
    """Re-fixation updates the SAME row (id stable) — current state."""
    user = await make_user(session)
    first = await set_user_intent(session, user.id, "travel_user", source="bot")
    created_before = first.created_at
    again = await set_user_intent(session, user.id, "travel_user", source="admin")
    assert again.id == first.id
    assert again.source == "admin"
    assert again.created_at > created_before
    count = await session.scalar(
        select(func.count()).select_from(UserIntent).where(UserIntent.user_id == user.id)
    )
    assert count == 1


async def test_set_user_intent_unknown_code_raises(session) -> None:
    user = await make_user(session)
    with pytest.raises(UnknownIntentError):
        await set_user_intent(session, user.id, "cheap_trips", source="bot")


async def test_set_user_intent_invalid_source_raises(session) -> None:
    user = await make_user(session)
    with pytest.raises(InvalidIntentValueError):
        await set_user_intent(session, user.id, "travel_user", source="magic")


async def test_set_user_intent_ai_source_with_confidence(session) -> None:
    user = await make_user(session)
    row = await set_user_intent(
        session, user.id, "club_membership", source="ai", confidence=0.83
    )
    assert row.source == "ai"
    assert row.confidence == pytest.approx(0.83)


async def test_user_can_hold_several_intents(session) -> None:
    """One person — several intents (BR §1.6); separate rows."""
    user = await make_user(session)
    await set_user_intent(session, user.id, "travel_user", source="bot")
    await set_user_intent(session, user.id, "passive_income", source="bot")
    rows = await list_user_intents(session, user.id)
    assert {row.source for row in rows} == {"bot"}
    assert len(rows) == 2


# --- review outcomes ---------------------------------------------------------


async def test_set_ai_result_review_updates_row(session) -> None:
    user = await make_user(session)
    result = await make_ai_result(session, user.id)
    await set_ai_result_review(session, result.id, "pending")
    updated = await set_ai_result_review(session, result.id, "confirmed")
    assert updated.review_status == "confirmed"


async def test_set_ai_result_review_invalid_status(session) -> None:
    user = await make_user(session)
    result = await make_ai_result(session, user.id)
    with pytest.raises(InvalidIntentValueError):
        await set_ai_result_review(session, result.id, "maybe")


async def test_set_ai_result_review_missing_row_returns_none(session) -> None:
    assert await set_ai_result_review(session, 424242, "confirmed") is None


# --- helpers -----------------------------------------------------------------


async def test_list_intents_returns_five(session) -> None:
    intents_list = await list_intents(session)
    assert [item.code for item in intents_list] == sorted(
        [
            "travel_user",
            "club_membership",
            "passive_income",
            "business_opportunity",
            "personal_consultation",
        ]
    )


def test_intent_display_name_localized() -> None:
    intent = Intent(code="travel_user", name_en="Travel User", name_ru="Путешествия")
    assert intent_display_name(intent, "ru") == "Путешествия"
    assert intent_display_name(intent, "en") == "Travel User"
    fallback = Intent(code="x", name_en=None, name_ru=None)
    assert intent_display_name(fallback, "ru") == "x"
