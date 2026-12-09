"""LLM adapter (MVP-017, Этап 1 — D-008).

Provider-agnostic OpenAI-compatible chat-completions client for the AI
scenarios of ТЗ §4.12/§4.13 (first: RU↔EN publication translation,
TRANSLATION_ENGINE.md). The provider is configured ONLY through Settings
(.env): LLM_ENABLED / LLM_API_KEY / LLM_BASE_URL / LLM_MODEL. Secrets never
reach the UI or the database; enabling the flag without a key fails fast.

Every call is journalled into ``ai_results`` by the caller
(ТЗ §4.12): input/output excerpts, model name, duration.

The HTTP transport is injectable for tests (mocked provider, no network).
"""

import json
import re
import time as time_module
from typing import Any

import httpx

from app.core.config import get_settings


class LLMDisabledError(RuntimeError):
    """LLM_ENABLED is off — the app works in manual mode."""


class LLMConfigError(RuntimeError):
    """LLM_ENABLED is on but the provider configuration is incomplete."""


class LLMError(RuntimeError):
    """Provider call failed (network, non-200, malformed payload)."""


def _derive_title(text: str) -> str:
    """Fallback title when the model returned no ``title``: the first
    sentence/line of the generated post, capped so it fits a headline."""
    head = re.split(r"(?<=[.!?…])\s+|\n", text.strip(), maxsplit=1)[0]
    head = head.strip().strip('"«»')
    if len(head) > 80:
        head = head[:77].rstrip() + "…"
    return head


def _normalize_title(title: str, text: str) -> str:
    """One line, ≤80 chars. The title goes into the caption gate window
    (``f"{title}\\n\\n{text}"`` sliced to the 1024-char Telegram caption) —
    an over-long headline would push the attribution marker out and hard-
    block photo posts into manual_review. Empty quotes-only input falls
    back to the derived title; a static word keeps the create flow usable."""
    head = re.sub(r"\s+", " ", str(title)).strip().strip('"«»')
    if not head:
        head = _derive_title(text)
    if len(head) > 80:
        head = head[:77].rstrip() + "…"
    return head or "Пост"


# D-049 (owner request 07.12.2026): a generated post must fit as a Telegram
# photo caption TOGETHER with the mandatory attribution — the text is
# capped at 1024 minus the attribution length. The title is counted too,
# so the caption gate can never reject a fresh draft for length.
GENERATED_ATTRIBUTIONS = {
    "ru": "Материал подготовлен независимым дистрибьютором MWR Life.",
    "en": "Material prepared by an independent distributor of MWR Life.",
}


def _utf16_len(text: str) -> int:
    """Telegram counts its caption limit in UTF-16 code units (most emoji
    cost 2), so the fitter measures the same way."""
    return len(text.encode("utf-16-le")) // 2


def generated_post_budget() -> int:
    """Max length of ``title + blank line + text`` WITHOUT the attribution
    line (and its separating blank line)."""
    from app.services.content import TELEGRAM_CAPTION_LIMIT

    longest = max(len(value) for value in GENERATED_ATTRIBUTIONS.values())
    return TELEGRAM_CAPTION_LIMIT - longest - 2


_SENTENCE_SEPARATORS = (". ", "! ", "? ", "… ", "\n")

# The attribution wordings the prompt asks for (GENERATED_ATTRIBUTIONS),
# matched from the start of the sentence so a marker word inside the body
# («путешествуйте независимо») is never taken for the attribution.
_ATTRIBUTION_PATTERNS = (
    # One sentence: a sentence continuing after the attribution on the same
    # line is body text, not part of it.
    re.compile(r"материал подготовлен независимым дистрибьютором[^.!?\n]*[.!?]?"),
    re.compile(r"material prepared by an independent[^.!?\n]*[.!?]?"),
)
# An unknown wording: the marker words together (a lone «независимо» in the
# body is not an attribution).
_FALLBACK_PATTERNS = (
    re.compile(r"независим\w*\s+дистрибьютор\w*"),
    re.compile(r"independent\s+distributor"),
)


def _sentence_start(text: str, pos: int) -> int:
    """Start of the sentence containing ``pos`` (0 when there is none)."""
    best, offset = -1, 0
    for sep in _SENTENCE_SEPARATORS:
        found = text.rfind(sep, 0, pos)
        if found > best:
            best, offset = found, len(sep)
    return best + offset if best != -1 else 0


def _sentence_end(text: str, pos: int) -> int:
    """End of the sentence starting at ``pos`` (its terminator excluded,
    a line break excluded too)."""
    for index in range(pos, len(text)):
        if text[index] == "\n":
            return index
        if text[index] in ".!?":
            return index + 1
    return len(text)


def _split_attribution(text: str) -> tuple[str, str, str]:
    """(text before, attribution sentence, text after it). The attribution
    is the LAST sentence that names the company; a marker word inside the
    body must not be mistaken for it. ("", "", text) when the model
    omitted it."""
    lowered = text.lower()
    spans = [
        match.span()
        for pattern in _ATTRIBUTION_PATTERNS
        for match in pattern.finditer(lowered)
    ]
    if not spans:  # an unknown wording: the sentence carrying the markers
        for pattern in _FALLBACK_PATTERNS:
            for match in pattern.finditer(lowered):
                spans.append(
                    (
                        _sentence_start(text, match.start()),
                        _sentence_end(text, match.end()),
                    )
                )
    if not spans:
        return "", "", text
    with_company = [span for span in spans if "mwr life" in lowered[span[0]: span[1]]]
    start, end = with_company[-1] if with_company else spans[-1]
    return text[:start].rstrip(), text[start:end].strip(), text[end:].strip()


def fit_generated_post(title: str, text: str) -> tuple[str, str]:
    """D-049: keep a generated draft inside the photo-caption budget. A
    draft that already fits is returned byte-identical; a longer one is
    cut at the last sentence boundary that fits, with the attribution kept
    intact at the end (a cut without a boundary ends with «…»)."""
    from app.services.content import TELEGRAM_CAPTION_LIMIT

    def trim(value: str, limit: int) -> str:
        while _utf16_len(value) > limit:  # emoji-heavy tails
            value = value[:-1].rstrip()
        return value

    body, attribution, _tail = _split_attribution(text)
    if not attribution or not body:
        # Not the fitter's case: no attribution, or it opens the post
        # (nothing to cut before it) — the approval check will refuse.
        return title, text
    if _utf16_len(title) + 2 + _utf16_len(text) <= TELEGRAM_CAPTION_LIMIT:
        return title, text
    room = max(
        TELEGRAM_CAPTION_LIMIT
        - _utf16_len(attribution) - 2 - _utf16_len(title) - 2,
        1,
    )
    if _utf16_len(body) > room:
        window = body[: room + 1]  # code points ≥ UTF-16 units: never short
        cut = max(window.rfind(sep) for sep in _SENTENCE_SEPARATORS)
        if cut > room // 2:
            body = trim(body[: cut + 1].rstrip(), room)
        else:
            # No sentence boundary in reach: end on a whole word with «…».
            word_end = window.rstrip().rfind(" ")
            candidate = window[:word_end] if word_end > room // 2 else window
            body = trim(candidate, max(room - 1, 1)).rstrip(",;: ") + "…"
        if not body.endswith((".", "!", "?", "…")):
            body = trim(body.rstrip(",;: "), max(room - 1, 1)) + "…"
    return title, f"{body}\n\n{attribution}" if body else attribution


class LLMAdapter:
    """OpenAI-compatible chat-completions client (D-008: Z.ai GLM first)."""

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport

    def _config(self) -> dict[str, str]:
        settings = get_settings()
        if not settings.llm_enabled:
            raise LLMDisabledError(
                "LLM выключен (LLM_ENABLED=false) — ручной режим"
            )
        if not settings.llm_api_key or not settings.llm_base_url:
            raise LLMConfigError(
                "LLM_ENABLED=true, но LLM_API_KEY/LLM_BASE_URL не заданы "
                "(секреты хранятся в .env, не в UI/БД)"
            )
        return {
            "api_key": settings.llm_api_key,
            "base_url": settings.llm_base_url.rstrip("/"),
            "model": settings.llm_model,
        }

    async def translate(
        self, text: str, source_language: str, target_language: str
    ) -> dict[str, Any]:
        """Translate a publication (title + body) RU↔EN.

        Returns {"translation", "model", "duration_ms"}. The system prompt
        enforces the ТЗ §7.2-12 invariant: фактические условия (числа,
        даты, валюты, названия) переносятся 1:1.
        """
        cfg = self._config()
        started = time_module.monotonic()
        system_prompt = (
            "Ты — переводчик публикаций турагентства. Переведи текст с "
            f"{source_language} на {target_language}. Инвариант: НЕ изменяй "
            "фактические условия — числа, даты, цены, валюты, названия "
            "отелей и компаний переносятся точно. Не добавляй обещаний "
            "дохода и не удаляй приписку независимого дистрибьютора. "
            'Ответь строго JSON: {"translation": "..."}'
        )
        try:
            with httpx.Client(timeout=60, transport=self._transport) as client:
                resp = client.post(
                    f"{cfg['base_url']}/chat/completions",
                    headers={"Authorization": f"Bearer {cfg['api_key']}"},
                    json={
                        "model": cfg["model"],
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": text},
                        ],
                        "temperature": 0.2,
                    },
                )
        except httpx.HTTPError as exc:
            raise LLMError(f"LLM provider unreachable: {exc}") from exc
        if resp.status_code != 200:
            raise LLMError(f"LLM provider HTTP {resp.status_code}")
        payload = resp.json()
        usage = (payload.get("usage") or {}).get("total_tokens")
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("LLM provider returned an unexpected payload") from exc
        match = re.search(r"\{.*\}", content, re.S)
        if not match:
            raise LLMError("LLM provider returned no JSON translation")
        try:
            translation = json.loads(match.group(0))["translation"]
        except (json.JSONDecodeError, KeyError) as exc:
            raise LLMError("LLM translation payload malformed") from exc
        duration_ms = int((time_module.monotonic() - started) * 1000)
        return {
            "translation": str(translation),
            "model": cfg["model"],
            "duration_ms": duration_ms,
            "tokens": usage,
        }


    async def generate(self, prompt: str, language: str) -> dict[str, Any]:
        """Generate a Telegram post draft from a free-form prompt
        (MVP-017 stage 2b, owner request). Compliance rules are embedded
        in the system prompt: attribution required, no income promises,
        no invented facts. Returns {title, text, model, duration_ms, tokens}
        — the title is generated with the post (owner request 02.12.2026:
        after generation both Studio fields are filled)."""
        cfg = self._config()
        lang_name = {"ru": "русском языке", "en": "English"}.get(
            language, language
        )
        budget = generated_post_budget()
        system_prompt = (
            "Ты — копирайтер туристической платформы World Travel Insider. "
            f"Напиши пост для Telegram на {lang_name} по сценарию "
            "пользователя. Обязательные правила: 1) в конце текста должна "
            f"быть приписка «{GENERATED_ATTRIBUTIONS['ru']}» "
            f"(для английского — '{GENERATED_ATTRIBUTIONS['en']}'); "
            "2) никаких обещаний гарантированного или "
            "пассивного дохода; 3) факты не выдумывай — при нехватке данных "
            "используй общие формулировки; 4) стиль — живой, дружелюбный, "
            "без канцелярита; эмодзи умеренно; 5) сначала подбери короткий "
            "цепляющий заголовок поста — до 80 символов, без кавычек и "
            f"хэштегов; 6) заголовок и текст поста без приписки вместе — не "
            f"более {budget} символов: с припиской они должны "
            "целиком помещаться под фотографией в Telegram (лимит подписи "
            "1024 символа). "
            'Ответь строго JSON: {"title": "заголовок", "text": "текст поста"}'
        )
        started = time_module.monotonic()
        try:
            with httpx.Client(timeout=90, transport=self._transport) as client:
                resp = client.post(
                    f"{cfg["base_url"]}/chat/completions",
                    headers={"Authorization": f"Bearer {cfg["api_key"]}"},
                    json={
                        "model": cfg["model"],
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": 0.7,
                    },
                )
        except httpx.HTTPError as exc:
            raise LLMError(f"LLM provider unreachable: {exc}") from exc
        if resp.status_code != 200:
            raise LLMError(f"LLM provider HTTP {resp.status_code}")
        # An abnormal answer (a non-JSON body, no text — e.g. a reasoning
        # model answering with ``content: null``) is a provider failure the
        # route turns into a readable 502, never an unhandled 500.
        try:
            payload = resp.json()
            content = payload["choices"][0]["message"]["content"]
        except ValueError as exc:
            raise LLMError("LLM provider returned a non-JSON answer") from exc
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise LLMError("LLM provider returned an unexpected payload") from exc
        if not isinstance(content, str):
            raise LLMError("LLM provider returned no text")
        usage = (payload.get("usage") or {}).get("total_tokens")
        match = re.search(r"\{.*\}", content, re.S)
        if not match:
            raise LLMError("LLM provider returned no JSON text")
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError as exc:
            raise LLMError("LLM generation payload malformed") from exc
        text = data.get("text")
        if not isinstance(text, str) or not text.strip():
            raise LLMError("LLM generation payload malformed")
        title = data.get("title")
        if not isinstance(title, str) or not title.strip():
            title = _derive_title(text)
        duration_ms = int((time_module.monotonic() - started) * 1000)
        # D-049: the draft lands in the Studio form already inside the
        # photo-caption budget.
        title, text = fit_generated_post(
            _normalize_title(title, text), str(text)
        )
        return {
            "title": title,
            "text": text,
            "model": cfg["model"],
            "duration_ms": duration_ms,
            "tokens": usage,
        }



def get_llm_adapter() -> LLMAdapter:
    """Default adapter for DI; tests construct LLMAdapter(transport=mock)."""
    return LLMAdapter()
