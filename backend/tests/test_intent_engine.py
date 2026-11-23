"""IntentEngine tests (MVP-005): deterministic keyword classification +
the ai_results journal invariant (ТЗ §4.12).

The engine is offline and deterministic (D-008 open — no external LLM):
same input always yields the same suggestion. Every call is journaled
with input, output JSON, model id, duration and confidence.
"""

import json

from sqlalchemy import select

from app.models.audience import AiResult, Intent
from app.models.identity import User
from app.models.seed import INTENTS
from app.services.intent_engine import (
    KEYWORD_MODEL_ID,
    KEYWORD_STEMS,
    IntentSuggestion,
    KeywordIntentEngine,
    classify_and_log,
    get_intent_engine,
    normalize_words,
)

_engine = KeywordIntentEngine()


async def classify(text: str, language: str = "ru"):
    return await _engine.classify(text, language)


# --- classification ----------------------------------------------------------


async def test_travel_ru_confident() -> None:
    """«хочу путешествовать дёшево» → travel_user, confidence >= 0.5."""
    suggestion = await classify("хочу путешествовать дёшево")
    assert suggestion.intent_code == "travel_user"
    assert suggestion.confidence >= 0.5
    assert "путешеств" in suggestion.matched_keywords


async def test_membership_en() -> None:
    assert (await classify("how much is membership", "en")).intent_code == (
        "club_membership"
    )


async def test_passive_income_ru() -> None:
    suggestion = await classify("заработок")
    assert suggestion.intent_code == "passive_income"
    assert suggestion.confidence > 0.0


async def test_business_opportunity_ru() -> None:
    assert (await classify("развивать команду")).intent_code == (
        "business_opportunity"
    )


async def test_personal_consultation_ru() -> None:
    assert (await classify("хочу поговорить с человеком")).intent_code == (
        "personal_consultation"
    )


async def test_yo_normalized_to_ye() -> None:
    """ё→е normalization: «перелёт» matches the «перелет» stem."""
    assert (await classify("перелёт в отель")).intent_code == "travel_user"


async def test_neutral_text_no_suggestion() -> None:
    for text in ["", "   ", "привет", "12345"]:
        suggestion = await classify(text)
        assert suggestion.intent_code is None
        assert suggestion.confidence == 0.0
        assert suggestion.matched_keywords == []


async def test_ambiguous_tie_no_suggestion() -> None:
    """Equal counters (membership + income) → no guess (INTENT_ENGINE.md)."""
    suggestion = await classify("членство или доход?")
    assert suggestion.intent_code is None
    assert suggestion.confidence == 0.0


async def test_mixed_language_is_understood() -> None:
    """Both dictionaries are always scanned (locale-independent bot)."""
    assert (await classify("хочу hotel в турции", "ru")).intent_code == "travel_user"
    assert (await classify("мне нужен консультация", "en")).intent_code == (
        "personal_consultation"
    )


def test_normalize_words_strips_punctuation() -> None:
    assert normalize_words("Отель, ЁЛКА! дёшево-3") == ["отель", "елка", "дешево", "3"]


def test_factory_returns_keyword_engine() -> None:
    """MVP-005 baseline until D-008 opens the LLM adapter slot."""
    engine = get_intent_engine()
    assert isinstance(engine, KeywordIntentEngine)
    assert engine.model_id == KEYWORD_MODEL_ID


# --- ai_results journal (ТЗ §4.12) -------------------------------------------


async def test_classify_and_log_journals_every_call(session) -> None:
    """Even a no-match call creates an ai_results row with model + duration."""
    suggestion, result = await classify_and_log(
        session, user_id=None, text="привет", language="ru"
    )
    assert suggestion.intent_code is None
    assert result.id is not None
    assert result.model == KEYWORD_MODEL_ID
    assert result.duration_ms > 0
    assert result.task_type == "intent_detection"
    assert result.review_status is None
    assert json.loads(result.output_json) == {"intent": None, "matched": []}
    await session.commit()


async def test_classify_and_log_confident_row(session) -> None:
    suggestion, result = await classify_and_log(
        session, user_id=None, text="хочу путешествовать дёшево", language="ru"
    )
    assert suggestion.intent_code == "travel_user"
    assert result.confidence == suggestion.confidence
    assert json.loads(result.output_json) == {
        "intent": "travel_user",
        "matched": sorted(["путешеств", "дешев"]),
    }
    rows = (
        (await session.execute(select(AiResult).where(AiResult.id == result.id)))
        .scalars()
        .all()
    )
    assert len(rows) == 1


async def test_input_truncated_to_1000(session) -> None:
    long_text = "путешествия " * 200  # 2600 chars
    _, result = await classify_and_log(
        session, user_id=None, text=long_text, language="ru"
    )
    assert len(long_text) > 1000
    assert len(result.input_text) == 1000


async def test_output_json_truncation_marks_the_cut(session) -> None:
    """Over-wide output is cut to the column width with an explicit '...'
    marker (review MVP-005a) — never silently halved. Validity of the
    stored JSON after the cut is NOT guaranteed (documented)."""

    class _LongMatchEngine:
        model_id = "test-long-output"

        async def classify(self, text: str, language: str):
            return IntentSuggestion("travel_user", 1.0, ["x" * 400, "y" * 400])

    _, result = await classify_and_log(
        session, user_id=None, text="anything", language="ru", engine=_LongMatchEngine()
    )
    assert len(result.output_json) == 500
    assert result.output_json.endswith("...")


async def test_journal_linked_to_user(session) -> None:
    user = User(display_name="Bot User", locale="ru", status="active")
    session.add(user)
    await session.flush()
    _, result = await classify_and_log(
        session, user_id=user.id, text="хочу отель", language="ru"
    )
    assert result.user_id == user.id
    await session.commit()


async def test_intent_vocabulary_matches_reference(session) -> None:
    """The engine vocabulary is exactly the seeded five-intent reference."""
    intents = (await session.execute(select(Intent))).scalars().all()
    assert sorted(intent.code for intent in intents) == sorted(
        [
            "travel_user",
            "club_membership",
            "passive_income",
            "business_opportunity",
            "personal_consultation",
        ]
    )
    for intent in intents:
        assert intent.name_en and intent.name_ru


def test_keyword_stems_keys_match_seed_intents() -> None:
    """Dictionary ↔ seed consistency (review MVP-005a): every intent code
    in the keyword dictionary is a seeded reference code and vice versa —
    a typo on either side can never create a silent dead keyword."""
    assert set(KEYWORD_STEMS.keys()) == {item["code"] for item in INTENTS}
