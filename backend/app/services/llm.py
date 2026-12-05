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
        system_prompt = (
            "Ты — копирайтер туристической платформы World Travel Insider. "
            f"Напиши пост для Telegram на {lang_name} по сценарию "
            "пользователя. Обязательные правила: 1) в конце текста должна "
            "быть приписка «Материал подготовлен независимым дистрибьютором "
            "MWR Life» "
            "(для английского — 'Material prepared by an independent MWR Life "
            "distributor'); 2) никаких обещаний гарантированного или "
            "пассивного дохода; 3) факты не выдумывай — при нехватке данных "
            "используй общие формулировки; 4) стиль — живой, дружелюбный, "
            "без канцелярита; эмодзи умеренно; 5) сначала подбери короткий "
            "цепляющий заголовок поста — до 80 символов, без кавычек и "
            "хэштегов. "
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
        payload = resp.json()
        usage = (payload.get("usage") or {}).get("total_tokens")
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("LLM provider returned an unexpected payload") from exc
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
        return {
            "title": _normalize_title(title, text),
            "text": str(text),
            "model": cfg["model"],
            "duration_ms": duration_ms,
            "tokens": usage,
        }



def get_llm_adapter() -> LLMAdapter:
    """Default adapter for DI; tests construct LLMAdapter(transport=mock)."""
    return LLMAdapter()
