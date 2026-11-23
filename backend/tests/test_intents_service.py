"""Intent fixation service tests (MVP-005): upsert semantics of the
current-state user_intents row, validation, review outcomes.

Review MVP-005a adds: insert-race recovery for the upsert, server-side
guardrails of ``set_ai_result_review`` (ownership / task type / pending
only) and confidence range validation for source='ai'."""

import pytest
from sqlalchemy import func, select

from app.models.audience import AiResult, Intent, UserIntent
from app.models.identity import User
from app.services import intents as intents_service
from app.services.intent_engine import KEYWORD_MODEL_ID, IntentSuggestion, log_intent_call
from app.services.intents import (
    InvalidIntentValueError,
    UnknownIntentError,
    intent_display_name,
    list_intents,
    list_user_intents,
    proposed_intent_code_from_output,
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


async def test_set_user_intent_race_loses_insert_updates_existing_row(
    monkeypatch, session, session_factory
) -> None:
    """Insert-race recovery (review MVP-005a P1): when a concurrent
    fixation of the same pair commits between our lookup and our flush,
    the INSERT fails on uq_user_intents_pair — the loser rolls back,
    adopts the winner's row and updates it in place. No IntegrityError
    escapes, the id is stable, no duplicate appears."""
    # The "concurrent winner": another session commits the pair first.
    async with session_factory() as other:
        user = User(display_name="Race User", locale="ru", status="active")
        other.add(user)
        await other.flush()
        intent = (
            await other.execute(select(Intent).where(Intent.code == "travel_user"))
        ).scalar_one()
        row = UserIntent(user_id=user.id, intent_id=intent.id, source="bot")
        other.add(row)
        await other.commit()
        user_id, existing_id = user.id, row.id

    # First lookup misses (the winner committed after it) — exactly the
    # interleaving the unique constraint then catches on flush.
    real_find = intents_service._find_user_intent
    calls = {"count": 0}

    async def flaky_find(session_, user_id_, intent_id_):
        calls["count"] += 1
        if calls["count"] == 1:
            return None
        return await real_find(session_, user_id_, intent_id_)

    monkeypatch.setattr(intents_service, "_find_user_intent", flaky_find)

    fixed = await set_user_intent(session, user_id, "travel_user", source="admin")

    assert calls["count"] >= 2  # recovery re-read happened
    assert fixed.id == existing_id  # upsert contract: stable id
    assert fixed.source == "admin"
    persisted = await session.get(UserIntent, existing_id)
    assert persisted.source == "admin"
    count = await session.scalar(
        select(func.count())
        .select_from(UserIntent)
        .where(UserIntent.user_id == user_id)
    )
    assert count == 1  # no duplicate row


async def test_set_user_intent_ai_confidence_out_of_range_raises(session) -> None:
    """source='ai' with confidence outside [0.0, 1.0] raises (module's
    InvalidIntentValueError style) — never silently clamped."""
    user = await make_user(session)
    with pytest.raises(InvalidIntentValueError):
        await set_user_intent(
            session, user.id, "travel_user", source="ai", confidence=1.5
        )
    with pytest.raises(InvalidIntentValueError):
        await set_user_intent(
            session, user.id, "travel_user", source="ai", confidence=-0.1
        )


async def test_set_user_intent_ai_confidence_bounds_accepted(session) -> None:
    """The [0.0, 1.0] bounds themselves are valid; None stays allowed."""
    user = await make_user(session)
    low = await set_user_intent(
        session, user.id, "travel_user", source="ai", confidence=0.0
    )
    high = await set_user_intent(
        session, user.id, "club_membership", source="ai", confidence=1.0
    )
    assert low.confidence == 0.0
    assert high.confidence == 1.0


async def test_user_can_hold_several_intents(session) -> None:
    """One person — several intents (BR §1.6); separate rows."""
    user = await make_user(session)
    await set_user_intent(session, user.id, "travel_user", source="bot")
    await set_user_intent(session, user.id, "passive_income", source="bot")
    rows = await list_user_intents(session, user.id)
    assert {row.source for row in rows} == {"bot"}
    assert len(rows) == 2


# --- review outcomes ---------------------------------------------------------


async def make_pending_ai_result(session, user_id: int) -> AiResult:
    """A journaled proposal actually shown to the user (review 'pending')."""
    result = await make_ai_result(session, user_id)
    result.review_status = "pending"
    await session.commit()
    return result


async def test_set_ai_result_review_updates_row(session) -> None:
    user = await make_user(session)
    result = await make_pending_ai_result(session, user.id)
    updated = await set_ai_result_review(
        session, result.id, "confirmed", user_id=user.id
    )
    assert updated is not None
    assert updated.review_status == "confirmed"


async def test_set_ai_result_review_invalid_status(session) -> None:
    user = await make_user(session)
    result = await make_pending_ai_result(session, user.id)
    with pytest.raises(InvalidIntentValueError):
        await set_ai_result_review(session, result.id, "maybe", user_id=user.id)


async def test_set_ai_result_review_missing_row_returns_none(session) -> None:
    user = await make_user(session)
    assert (
        await set_ai_result_review(session, 424242, "confirmed", user_id=user.id)
        is None
    )


async def test_set_ai_result_review_refuses_foreign_user(session) -> None:
    """A review answer is bound to the row's owner (review MVP-005a P2):
    a stranger's answer never touches somebody else's journal row."""
    owner = await make_user(session, "Owner User")
    stranger = await make_user(session, "Stranger User")
    result = await make_pending_ai_result(session, owner.id)
    refused = await set_ai_result_review(
        session, result.id, "confirmed", user_id=stranger.id
    )
    assert refused is None
    assert result.review_status == "pending"


async def test_set_ai_result_review_refuses_foreign_task_type(session) -> None:
    """Only intent_detection rows are reviewable through this path."""
    user = await make_user(session)
    result = await make_pending_ai_result(session, user.id)
    result.task_type = "lead_scoring"
    await session.commit()
    refused = await set_ai_result_review(
        session, result.id, "confirmed", user_id=user.id
    )
    assert refused is None
    assert result.review_status == "pending"


async def test_set_ai_result_review_refuses_non_pending_row(session) -> None:
    """Already-answered or never-shown rows are refused silently: the
    journal's review outcome changes exactly once (pending → answer)."""
    user = await make_user(session)
    result = await make_ai_result(session, user.id)
    await session.commit()  # review_status is NULL: never shown
    assert (
        await set_ai_result_review(session, result.id, "confirmed", user_id=user.id)
        is None
    )
    assert result.review_status is None
    result.review_status = "confirmed"
    await session.commit()
    assert (
        await set_ai_result_review(session, result.id, "rejected", user_id=user.id)
        is None
    )
    assert result.review_status == "confirmed"


def test_proposed_intent_code_from_output_parses_journal() -> None:
    """Server-side proposal parsing (review MVP-005a): the journaled
    output_json — not callback_data — decides what was proposed."""
    assert (
        proposed_intent_code_from_output(
            '{"intent": "travel_user", "matched": ["путешеств"]}'
        )
        == "travel_user"
    )
    assert proposed_intent_code_from_output('{"intent": null, "matched": []}') is None
    assert proposed_intent_code_from_output("not json at all") is None
    assert proposed_intent_code_from_output('["travel_user"]') is None
    assert proposed_intent_code_from_output("") is None
    assert proposed_intent_code_from_output(None) is None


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
