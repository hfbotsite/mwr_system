"""LLM adapter tests (MVP-017 Этап 1, D-008): mocked provider transport —
no network. Covers the flag/config guards, the happy path and the
ai_results journalling contract (ТЗ §4.12)."""

import httpx
import json
import pytest

from app.core.config import get_settings

from app.models.audience import AiResult
from app.services.llm import (
    LLMAdapter,
    LLMConfigError,
    LLMDisabledError,
    LLMError,
)


def _provider(translation: str = "Best hotels and resorts for your vacation") -> httpx.BaseTransport:
    """Mock OpenAI-compatible provider transport."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        assert request.headers["Authorization"].startswith("Bearer ")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"translation": "' + translation + '"}'
                        }
                    }
                ]
            },
        )

    return httpx.MockTransport(handler)


async def test_translate_disabled_by_default(monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_enabled", False)
    adapter = LLMAdapter()
    with pytest.raises(LLMDisabledError):
        adapter.translate("Текст", "ru", "en")


async def test_translate_enabled_without_key_fails_fast(monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_enabled", True)
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.example.com/v4")
    with pytest.raises(LLMConfigError):
        LLMAdapter().translate("Текст", "ru", "en")


async def test_translate_happy_path(monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_enabled", True)
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.example.com/v4")
    monkeypatch.setattr(settings, "llm_model", "glm-test")
    result = LLMAdapter(transport=_provider()).translate(
        "Лучшие отели и курорты", "ru", "en"
    )
    assert result["translation"].startswith("Best hotels")
    assert result["model"] == "glm-test"
    assert result["duration_ms"] >= 0


async def test_translate_provider_failure(monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_enabled", True)
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.example.com/v4")

    def fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "unavailable"})

    with pytest.raises(LLMError):
        LLMAdapter(transport=httpx.MockTransport(fail_handler)).translate(
            "Текст", "ru", "en"
        )


async def test_translation_journal_contract(session, monkeypatch) -> None:
    """The caller journals every AI translation into ai_results (ТЗ §4.12):
    task_type, model, input/output excerpts, duration."""
    from datetime import datetime, timezone
    from sqlalchemy import select

    settings = get_settings()
    monkeypatch.setattr(settings, "llm_enabled", True)
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.example.com/v4")
    monkeypatch.setattr(settings, "llm_model", "glm-test")

    text = "Красивые направления и отели к отпуску."
    result = LLMAdapter(transport=_provider()).translate(text, "ru", "en")
    session.add(
        AiResult(
            task_type="translation",
            user_id=None,
            input_text=text[:1000],
            output_json=json.dumps({"translation": result["translation"]})[:500],
            model=result["model"],
            confidence=0.0,
            duration_ms=result["duration_ms"],
            created_at=datetime.now(timezone.utc),
        )
    )
    await session.commit()

    row = (
        await session.execute(
            select(AiResult).where(AiResult.task_type == "translation")
        )
    ).scalar_one()
    assert row.model == "glm-test"
    assert json.loads(row.output_json)["translation"].startswith("Best hotels")
    assert row.duration_ms is not None
