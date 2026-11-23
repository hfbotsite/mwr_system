"""Intent Engine (MVP-005): protocol + deterministic keyword baseline.

D-008 (AI provider) is OPEN: there is NO external LLM here. The
``KeywordIntentEngine`` is a fully deterministic, offline baseline; the
``IntentEngine`` protocol below is the extension point for a future LLM
adapter (swap ``get_intent_engine`` — no changes to callers, AGENTS.md
adapter requirement).

Every call MUST be journaled to ``ai_results`` (ТЗ §4.12 invariant):
input, output, model, duration, confidence — via ``classify_and_log`` /
``log_intent_call``. The engine only PROPOSES; the user (or a manager)
decides — AI_GUARDRAILS.md. Nothing here qualifies a funnel stage (D-010
open); fixing an intent always requires explicit user choice.

Classification rule (INTENT_ENGINE.md): normalize (lowercase, ё→е,
punctuation stripped), a keyword matches when a word STARTS WITH the
stem (Russian/English morphology tolerance), count matched distinct
keywords per intent; intent = the unique maximum; a tie (ambiguous text)
or zero matches → no suggestion. confidence = min(1.0, matched/3).

Both language dictionaries are always evaluated: users mix languages
(the menu buttons already accept either locale), and ``language`` is
advisory metadata (kept in the protocol for the future LLM adapter).
"""

import json
import re
import time
from dataclasses import dataclass, field
from typing import Optional, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audience import AiResult

# Engine id logged into ai_results.model for every keyword-baseline call.
KEYWORD_MODEL_ID = "keyword-ru-en-v1"

# Proposal threshold for the bot free-text flow (INTENT_ENGINE.md):
# a suggestion is shown to the user only at confidence >= 0.5.
PROPOSAL_CONFIDENCE_THRESHOLD = 0.5

# Keyword stems per intent (BUSINESS_REQUIREMENTS §1 semantics, ТЗ §4.2).
# Prefix matching, not substring: "тур" matches "туры/турист" but not
# "структура"; stems are normalized the same way as the text (ё→е).
KEYWORD_STEMS: dict[str, tuple[str, ...]] = {
    "travel_user": (
        # RU: путешествия, отели, туры, бронирование, курорты, перелёты,
        # круизы, отпуск, дёшево (экономия — BR §1.1).
        "путешеств",
        "отел",
        "тур",
        "бронир",
        "курорт",
        "перелет",
        "круиз",
        "отпуск",
        "дешев",
        # EN
        "travel",
        "hotel",
        "flight",
        "booking",
        "vacation",
        "resort",
        "cruise",
        "trip",
        "tour",
    ),
    "club_membership": (
        # RU: членство, клуб, стоимость, подписка, скидки
        "членств",
        "клуб",
        "стоимост",
        "подписк",
        "скидк",
        # EN
        "membership",
        "club",
        "price",
        "subscription",
        "discount",
    ),
    "passive_income": (
        # RU: доход, заработок/заработка/зарабатывать, пассивный
        "доход",
        "заработ",
        "пассивн",
        # EN
        "income",
        "earn",
        "passive",
        "money",
    ),
    "business_opportunity": (
        # RU: бизнес, партнёрство, команда, сетевой, карьера
        "бизнес",
        "партнер",
        "команд",
        "сетев",
        "карьер",
        # EN
        "business",
        "partner",
        "team",
        "career",
        "network",
    ),
    "personal_consultation": (
        # RU: консультация, поговорить, вопрос, помощь
        "консультаци",
        "поговор",
        "вопрос",
        "помощ",
        # EN
        "consult",
        "talk",
        "question",
        "help",
        "advice",
    ),
}

_WORD_RE = re.compile(r"[^0-9a-zа-я]+")


def normalize_words(text: str) -> list[str]:
    """Lowercase, ё→е, split off punctuation; non-empty word tokens."""
    lowered = (text or "").lower().replace("ё", "е")
    return [word for word in _WORD_RE.split(lowered) if word]


@dataclass(frozen=True)
class IntentSuggestion:
    """Result of one classify() call (proposal only — never a decision)."""

    intent_code: Optional[str]
    confidence: float
    matched_keywords: list[str] = field(default_factory=list)


class IntentEngine(Protocol):
    """Extension point for intent classification (LLM adapter after D-008).

    Implementations MUST be replaceable via ``get_intent_engine`` without
    touching callers, and every call MUST be journaled (ai_results) by the
    caller — the engine itself never writes.
    """

    model_id: str

    async def classify(self, text: str, language: str) -> IntentSuggestion:
        """Classify free text into one of the five intents (or None)."""
        ...


class KeywordIntentEngine:
    """Deterministic keyword baseline — no external calls, offline.

    Tie between intents (ambiguous text) yields NO suggestion rather than
    a guess: a wrong proposal is worse than asking the user directly
    (INTENT_ENGINE.md, AI_GUARDRAILS.md).
    """

    model_id = KEYWORD_MODEL_ID

    async def classify(self, text: str, language: str) -> IntentSuggestion:
        del language  # advisory only; RU+EN dictionaries are always scanned
        words = normalize_words(text)
        counts: dict[str, list[str]] = {}
        for intent_code, stems in KEYWORD_STEMS.items():
            matched = sorted(
                stem for stem in stems if any(w.startswith(stem) for w in words)
            )
            if matched:
                counts[intent_code] = matched
        if not counts:
            return IntentSuggestion(None, 0.0, [])
        best_count = max(len(matched) for matched in counts.values())
        winners = [
            code for code, matched in counts.items() if len(matched) == best_count
        ]
        if len(winners) != 1:
            # Ambiguous: equal counters — no guess, no proposal.
            return IntentSuggestion(None, 0.0, [])
        winner = winners[0]
        return IntentSuggestion(
            winner, min(1.0, best_count / 3), counts[winner]
        )


def get_intent_engine() -> IntentEngine:
    """Factory for the active engine.

    MVP-005: the deterministic keyword baseline (D-008 open — no external
    provider). After D-008 an LLM adapter implementing ``IntentEngine``
    replaces this return value; callers and the ai_results journal stay
    unchanged (AI_ARCHITECTURE.md).
    """
    return KeywordIntentEngine()


OUTPUT_JSON_LIMIT = 500


def truncate_output_json(payload: str, limit: int = OUTPUT_JSON_LIMIT) -> str:
    """Fit the serialized output into the column width.

    An over-long payload is cut to ``limit - 3`` chars plus an explicit
    ``'...'`` marker (review MVP-005a) — never silently halved without
    one. NOTE: the stored value is NOT guaranteed to remain valid JSON
    after the cut; the marker documents it so readers can tell a
    truncated row from a complete one.
    """
    if len(payload) <= limit:
        return payload
    return payload[: limit - 3] + "..."


async def log_intent_call(
    session: AsyncSession,
    *,
    user_id: Optional[int],
    input_text: str,
    suggestion: IntentSuggestion,
    model_id: str,
    duration_ms: int,
    task_type: str = "intent_detection",
    commit: bool = False,
) -> AiResult:
    """Journal one IntentEngine call to ai_results (ТЗ §4.12 invariant).

    ``input_text`` is truncated to 1000 chars, the output is stored as the
    compact JSON ``{"intent": <code|null>, "matched": [...]}`` (cut with an
    explicit ``'...'`` marker when over 500 chars — validity of the stored
    JSON is then not guaranteed). The row starts with review_status=NULL;
    when the bot actually SHOWS the proposal it flips the row to 'pending'
    until the user answers. No commit by default — the caller owns the
    transaction.
    """
    output = {"intent": suggestion.intent_code, "matched": suggestion.matched_keywords}
    row = AiResult(
        task_type=task_type,
        user_id=user_id,
        input_text=(input_text or "")[:1000],
        output_json=truncate_output_json(
            json.dumps(output, ensure_ascii=False)
        ),
        model=model_id,
        confidence=suggestion.confidence if suggestion.intent_code else None,
        duration_ms=duration_ms,
    )
    session.add(row)
    await session.flush()
    if commit:
        await session.commit()
    return row


async def classify_and_log(
    session: AsyncSession,
    *,
    user_id: Optional[int],
    text: str,
    language: str,
    engine: Optional[IntentEngine] = None,
    commit: bool = False,
) -> tuple[IntentSuggestion, AiResult]:
    """Classify with the active engine and journal the call in one step.

    ``duration_ms`` is measured around classify() and rounded up to whole
    milliseconds (a sub-ms call is logged as 1ms — the column is integer).
    """
    active_engine = engine if engine is not None else get_intent_engine()
    started = time.perf_counter()
    suggestion = await active_engine.classify(text, language)
    duration_ms = max(1, round((time.perf_counter() - started) * 1000))
    result = await log_intent_call(
        session,
        user_id=user_id,
        input_text=text,
        suggestion=suggestion,
        model_id=active_engine.model_id,
        duration_ms=duration_ms,
        commit=commit,
    )
    return suggestion, result
