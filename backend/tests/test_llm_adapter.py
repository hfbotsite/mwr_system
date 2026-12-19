"""LLM adapter tests (MVP-017 Этап 1, D-008): mocked provider transport —
no network. Covers the flag/config guards, the happy path and the
ai_results journalling contract (ТЗ §4.12)."""

import httpx
import json
import pytest
from sqlalchemy import select

from app.core.config import get_settings

settings = get_settings()

from conftest import bearer, make_user
from app.services.content import process_pending_publications
from tests.test_content_pipeline import (
    CLEAN_TEXT,
    FakeMessage,
    make_channel,
    make_item,
    request_publication,
)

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
        await adapter.translate("Текст", "ru", "en")


async def test_translate_enabled_without_key_fails_fast(monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_enabled", True)
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.example.com/v4")
    with pytest.raises(LLMConfigError):
        await LLMAdapter().translate("Текст", "ru", "en")


async def test_translate_happy_path(monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_enabled", True)
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.example.com/v4")
    monkeypatch.setattr(settings, "llm_model", "glm-test")
    result = await LLMAdapter(transport=_provider()).translate(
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
        await LLMAdapter(transport=httpx.MockTransport(fail_handler)).translate(
            "Текст", "ru", "en"
        )


async def test_translation_journal_contract(session, monkeypatch) -> None:
    """The caller journals every AI translation into ai_results (ТЗ §4.12):
    task_type, model, input/output excerpts, duration."""
    from datetime import datetime, timezone
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_enabled", True)
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.example.com/v4")
    monkeypatch.setattr(settings, "llm_model", "glm-test")

    text = "Красивые направления и отели к отпуску."
    result = await LLMAdapter(transport=_provider()).translate(text, "ru", "en")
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


class _FakeAdapter:
    """Deterministic fake adapter for ai_draft_translation tests."""

    def __init__(self, title: str, body: str) -> None:
        self.title = title
        self.body = body
        self.calls: list[tuple[str, str]] = []

    async def translate(self, text: str, source_language: str, target_language: str):
        self.calls.append((text[:40], target_language))
        return {
            "translation": self.title if text == "Обзор направления" else self.body,
            "model": "glm-test",
            "duration_ms": 12,
        }


async def test_ai_draft_translation_success(session) -> None:
    """Stage 2: LLM drafts title+body, the fact check passes, the result is
    a DRAFT and journalled into ai_results."""
    from app.models.content import ContentItem
    from app.services.content import ai_draft_translation

    item = ContentItem(
        title="Обзор направления",
        body_text="Турция, отели 4 звезды, цены от 100 и вылет 2026-05-01. Независимый дистрибьютор.",
        language="ru",
    )
    session.add(item)
    await session.commit()

    adapter = _FakeAdapter(
        title="Destination overview",
        body="Turkey, 4-star hotels, prices from 100 and departure 2026-05-01. Independent distributor.",
    )
    translation = await ai_draft_translation(session, adapter, item, "en", None)
    assert translation.status == "draft"
    assert translation.language == "en"
    assert "2026-05-01" in translation.body_text and "100" in translation.body_text
    row = (
        await session.execute(select(AiResult).where(AiResult.task_type == "translation"))
    ).scalar_one()
    assert row.model == "glm-test"


async def test_ai_draft_rejects_lost_facts(session) -> None:
    """ТЗ §7.2-12: a draft that drops numeric facts from the source is
    rejected with 422-worthy ValueError and NOT saved."""
    from app.models.content import ContentItem
    from app.services.content import ai_draft_translation

    item = ContentItem(
        title="Обзор направления",
        body_text="Отели 4 звезды, цены от 100, вылет 2026-05-01. Независимый дистрибьютор.",
        language="ru",
    )
    session.add(item)
    await session.commit()

    adapter = _FakeAdapter(
        title="Destination overview",
        body="Hotels, great prices, departure soon. Independent distributor.",
    )
    with pytest.raises(ValueError, match="фактические условия"):
        await ai_draft_translation(session, adapter, item, "en", None)
    remaining = (
        await session.execute(select(AiResult).where(AiResult.task_type == "translation"))
    ).scalars().all()
    assert remaining == []


class _FakeEndpointAdapter(_FakeAdapter):
    """Adapter stub for the API endpoint test (get_llm_adapter override)."""


async def test_ai_draft_endpoint_disabled_and_draft(client, monkeypatch) -> None:
    """POST /content/items/{id}/translations/ai-draft: 503 in manual mode;
    with a mocked adapter — 201 draft (content:manage only)."""
    import app.api.v1.content as content_api

    cm = await make_user(client, "cm-ai@example.com", role_codes=["content_manager"])
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Обзор направления",
              "body_text": "Отели 4 звезды, цены от 100, вылет 2026-05-01. Независимый дистрибьютор.",
              "language": "ru"},
        headers=bearer(cm["token"]),
    )
    assert item.status_code == 201
    item_id = item.json()["id"]

    monkeypatch.setattr(settings, "llm_enabled", False)
    disabled = await client.post(
        f"/api/v1/content/items/{item_id}/translations/ai-draft",
        json={"target_language": "en"},
        headers=bearer(cm["token"]),
    )
    assert disabled.status_code == 503

    monkeypatch.setattr(settings, "llm_enabled", True)
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.example.com/v4")
    monkeypatch.setattr(
        content_api,
        "get_llm_adapter",
        lambda: _FakeEndpointAdapter(
            title="Destination overview",
            body="Turkey, 4-star hotels, prices from 100 and departure 2026-05-01. Independent distributor.",
        ),
    )
    draft = await client.post(
        f"/api/v1/content/items/{item_id}/translations/ai-draft",
        json={"target_language": "en"},
        headers=bearer(cm["token"]),
    )
    assert draft.status_code in (200, 201)
    body = draft.json()
    assert body["status"] == "draft" and body["language"] == "en"
    assert "2026-05-01" in body["body_text"]

    partner = await make_user(client, "p-ai@example.com", role_codes=["partner"])
    denied = await client.post(
        f"/api/v1/content/items/{item_id}/translations/ai-draft",
        json={"target_language": "en"},
        headers=bearer(partner["token"]),
    )
    assert denied.status_code == 403


async def test_approve_auto_draft_second_language(client, monkeypatch) -> None:
    """Stage 3 (variant B): approving a RU publication auto-creates the EN
    draft; approving with LLM off leaves translations untouched."""
    cm = await make_user(client, "cm-auto@example.com", role_codes=["content_manager"])
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Обзор направления",
              "body_text": "Отели 4 звезды, цены от 100. Независимый дистрибьютор.",
              "language": "ru"},
        headers=bearer(cm["token"]),
    )
    item_id = item.json()["id"]
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "telegram_auto", "chat_id": "@auto"},
        headers=bearer(cm["token"]),
    )
    pub = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "channel_id": channel.json()["id"],
              "mode": "manual_review"},
        headers=bearer(cm["token"]),
    )
    pub_id = pub.json()["id"]

    # LLM off: approval works, no EN draft appears.
    monkeypatch.setattr(settings, "llm_enabled", False)
    ok = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve",
        headers=bearer(cm["token"]),
    )
    assert ok.status_code == 200
    lst = await client.get("/api/v1/content/translations", headers=bearer(cm["token"]))
    assert lst.json()["items"] == []

    # Recreate the publication (first one approved) and approve with LLM on
    # + mocked adapter -> EN draft appears.
    monkeypatch.setattr(settings, "llm_enabled", True)
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.example.com/v4")
    import app.api.v1.content as content_api
    monkeypatch.setattr(
        content_api,
        "get_llm_adapter",
        lambda: _FakeEndpointAdapter(
            title="Destination overview",
            body="Hotels 4-star, prices from 100. Independent distributor.",
        ),
    )
    pub2 = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "channel_id": channel.json()["id"],
              "mode": "manual_review"},
        headers=bearer(cm["token"]),
    )
    ok2 = await client.post(
        f"/api/v1/content/publications/{pub2.json()['id']}/approve",
        headers=bearer(cm["token"]),
    )
    assert ok2.status_code == 200
    lst2 = await client.get("/api/v1/content/translations", headers=bearer(cm["token"]))
    rows = [t for t in lst2.json()["items"] if t["content_item_id"] == item_id]
    assert len(rows) == 1 and rows[0]["language"] == "en"
    assert rows[0]["status"] == "draft"
    assert "100" in rows[0]["body_text"]


async def test_deliver_now_endpoint(client, monkeypatch) -> None:
    """POST /content/publications/{id}/deliver: immediate delivery of one
    approved publication (owner request). 503 without BOT_TOKEN; success
    path calls the scoped loop and reports the outcome."""
    import app.api.v1.content as content_api

    cm = await make_user(client, "cm-dl@example.com", role_codes=["content_manager"])
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Обзор направления",
              "body_text": "Текст независимого дистрибьютора.",
              "language": "ru"},
        headers=bearer(cm["token"]),
    )
    item_id = item.json()["id"]
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "telegram_dln", "chat_id": "@dln"},
        headers=bearer(cm["token"]),
    )
    pub = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "channel_id": channel.json()["id"],
              "mode": "manual_review"},
        headers=bearer(cm["token"]),
    )
    pub_id = pub.json()["id"]
    await client.post(
        f"/api/v1/content/publications/{pub_id}/approve",
        headers=bearer(cm["token"]),
    )

    monkeypatch.setattr(settings, "llm_enabled", False)  # no auto-draft here
    monkeypatch.setattr(settings, "bot_token", "")
    res = await client.post(
        f"/api/v1/content/publications/{pub_id}/deliver",
        headers=bearer(cm["token"]),
    )
    assert res.status_code == 503

    called = {}

    async def fake_loop(publication_id, session_factory, bot_token=None):
        called["id"] = publication_id
        return {"delivered": 1, "failed": 0}

    monkeypatch.setattr(settings, "bot_token", "123456:TEST-TOKEN")
    monkeypatch.setattr(content_api, "deliver_publication_now", fake_loop)
    res = await client.post(
        f"/api/v1/content/publications/{pub_id}/deliver",
        headers=bearer(cm["token"]),
    )
    assert res.status_code == 200
    # The endpoint reports the ROW's status, not a guess from the outcome:
    # the fake loop left the row untouched, so it is still "approved".
    # D-077: the response carries the pair result too (None — no pair).
    assert res.json() == {"outcome": {"delivered": 1, "failed": 0},
                          "status": "approved", "pair": None}
    assert called["id"] == pub_id


async def test_approve_auto_translate_opt_out(client, monkeypatch) -> None:
    """auto_translate=false on approval skips the EN draft (UI toggle)."""
    cm = await make_user(client, "cm-noat@example.com", role_codes=["content_manager"])
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Обзор направления", "body_text": "Текст независимого дистрибьютора MWR Life.",
              "language": "ru"},
        headers=bearer(cm["token"]),
    )
    item_id = item.json()["id"]
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "telegram_noat", "chat_id": "@noat"},
        headers=bearer(cm["token"]),
    )
    pub = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "channel_id": channel.json()["id"],
              "mode": "manual_review"},
        headers=bearer(cm["token"]),
    )
    monkeypatch.setattr(settings, "llm_enabled", True)
    import app.api.v1.content as content_api
    monkeypatch.setattr(
        content_api,
        "get_llm_adapter",
        lambda: _FakeEndpointAdapter(title="Overview", body="Text independent distributor MWR Life."),
    )
    ok = await client.post(
        f"/api/v1/content/publications/{pub.json()['id']}/approve?auto_translate=false",
        headers=bearer(cm["token"]),
    )
    assert ok.status_code == 200
    lst = await client.get("/api/v1/content/translations", headers=bearer(cm["token"]))
    assert lst.json()["items"] == []


async def test_manual_deliver_not_duplicated_by_poller(
    session, session_factory
) -> None:
    """Owner check: a post delivered manually (status -> published) is NOT
    re-delivered by the bot outbox poller (which selects only `approved`)."""
    from app.services.content import deliver_publication_now

    channel = await make_channel(session, code="telegram_dup", chat_id="@dup")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/dup")
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None
    )
    assert publication.status == "approved"

    sends: list[str] = []

    class RecordingBot:
        async def send_message(self, chat_id, text, entities=None, **kwargs):
            sends.append(chat_id)
            return FakeMessage()

    # Manual delivery (the /deliver endpoint path, scoped to one row).
    outcome = await process_pending_publications(
        RecordingBot(), session_factory, publication_id=publication.id
    )
    assert outcome == {"delivered": 1, "failed": 0}
    from app.models.content import ContentPublication
    async with session_factory() as check:
        status_now = (
            await check.execute(
                select(ContentPublication.status).where(
                    ContentPublication.id == publication.id
                )
            )
        ).scalar_one()
    assert status_now == "published"

    # The bot outbox poller (full loop, no scope) must NOT resend it.
    outcome2 = await process_pending_publications(RecordingBot(), session_factory)
    assert outcome2 == {"delivered": 0, "failed": 0}
    assert sends == ["@dup"]  # exactly one Telegram send in total


def _generation_provider(title: str | None, text: str) -> httpx.BaseTransport:
    """Mock provider for the post-generation scenario."""

    payload: dict[str, str] = {"text": text}
    if title is not None:
        payload["title"] = title

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        assert request.headers["Authorization"].startswith("Bearer ")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(payload, ensure_ascii=False)
                        }
                    }
                ]
            },
        )

    return httpx.MockTransport(handler)


def _enable_llm(monkeypatch) -> None:
    monkeypatch.setattr(settings, "llm_enabled", True)
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.example.com/v4")
    monkeypatch.setattr(settings, "llm_model", "glm-test")


async def test_generate_returns_title_and_text(monkeypatch) -> None:
    _enable_llm(monkeypatch)
    result = await LLMAdapter(
        transport=_generation_provider(
            "Зимний отдых в Новой Зеландии",
            "Ледники, фьорды и термальные источники. "
            "Материал подготовлен независимым дистрибьютором MWR Life",
        )
    ).generate("Зимний отдых в Новой Зеландии", "ru")
    assert result["title"] == "Зимний отдых в Новой Зеландии"
    assert result["text"].startswith("Ледники")
    assert result["model"] == "glm-test"


async def test_generate_falls_back_to_first_sentence(monkeypatch) -> None:
    """An old-style payload without a title still works: the title is
    derived from the first sentence, the text is kept whole."""
    _enable_llm(monkeypatch)
    result = await LLMAdapter(
        transport=_generation_provider(
            None,
            "Ледники, фьорды и термальные источники. "
            "Материал подготовлен независимым дистрибьютором MWR Life",
        )
    ).generate("Зимний отдых в Новой Зеландии", "ru")
    assert result["title"] == "Ледники, фьорды и термальные источники."
    assert result["text"].startswith("Ледники")
    assert "MWR Life" in result["text"]


async def test_generate_endpoint_returns_title(
    client: httpx.AsyncClient, monkeypatch
) -> None:
    """The Studio create button needs both fields filled: the endpoint must
    return the generated title along with the text (bug found 02.12.2026 —
    a generated post could not be created because the title stayed empty,
    so the button stayed disabled and no POST /content/items was sent)."""
    _enable_llm(monkeypatch)
    import app.api.v1.content as content_module

    monkeypatch.setattr(
        content_module,
        "get_llm_adapter",
        lambda: LLMAdapter(
            transport=_generation_provider(
                "Заголовок поста",
                "Текст поста. Материал подготовлен независимым дистрибьютором MWR Life",
            )
        ),
    )
    owner = await make_user(client, "owner-gen@example.com", role_codes=["owner"])
    resp = await client.post(
        "/api/v1/content/generate",
        json={"prompt": "Зимний отдых в Новой Зеландии", "language": "ru"},
        headers=bearer(owner["token"]),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["title"] == "Заголовок поста"
    assert resp.json()["text"].startswith("Текст поста")


async def test_generate_requires_non_blank_text(monkeypatch) -> None:
    """A payload without usable ``text`` is a provider error, not a post."""
    _enable_llm(monkeypatch)
    adapter = LLMAdapter(transport=_generation_provider("Только заголовок", "   "))
    with pytest.raises(LLMError):
        await adapter.generate("Промпт", "ru")
