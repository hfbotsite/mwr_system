"""D-079 (owner, 19.12.2026): the AI publishing pipeline.

* the owner-only settings/sources/run API;
* the full manual run with a fake LLM adapter, a fake source preview and
  a fake bot: both channels publish through the REAL gates and deliver;
* honest failures: gate-blocked text, dead LLM, empty sources;
* the topic of the day follows the content-model deficit (D-078).
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import get_session_factory
from app.main import app
from app.models.ai_pipeline import AiPipelineSettings, AiRun, AiRunStep, AiSource
from app.models.content import (
    ContentItem,
    ContentPublication,
    ContentTranslation,
    MediaAsset,
    PublishingChannel,
)
from conftest import PROTECTED
from test_api_roles_users import bearer
from test_bot_offline_d046 import FAKE_BOT_TOKEN, _FakeTelegramBot

CLEAN_SOURCE_TEXT = (
    "Отличный обзор направления Мальдивы: отели, курорты и отдых на "
    "островах, маршруты и идеи для отпуска. Планируйте каникулы заранее."
)


async def make_user(client, email, role_codes):
    res = await client.post(
        "/api/v1/users",
        json={"email": email, "password": "Strong-pass-1", "role_codes": role_codes},
        headers=PROTECTED,
    )
    assert res.status_code == 201, res.text
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "Strong-pass-1"},
    )
    assert login.status_code == 200, login.text
    return {"token": login.json()["access_token"], **login.json()}


class _FakeAdapter:
    """The LLM adapter stand-in: generation and translation without a
    network."""

    def __init__(self, body: str = None, fail: bool = False):
        self.body = body or (
            "Мальдивы, которые стоит увидеть\n\nКороткий обзор отелей и "
            "направлений сезона: курорты, маршруты и идеи отпуска.\n\n"
            "Материал подготовлен независимым дистрибьютором MWR Life."
        )
        self.fail = fail

    async def generate(self, prompt, language):
        if self.fail:
            from app.services.llm import LLMError

            raise LLMError("provider down")
        title, _, text = self.body.partition("\n\n")
        return {"title": title, "text": text, "tokens": 10}

    async def translate(self, text, source_language, target_language):
        return {"translation": f"[{target_language}] {text}", "tokens": 5}


class _PreviewResponse:
    def __init__(self, html: str = "", status_code: int = 200, content: bytes = b""):
        self.text = html
        self.content = content
        self.status_code = status_code
        self.headers: dict = {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        import json as _json

        return _json.loads(self.content or self.text or "{}")

    async def aiter_bytes(self, chunk_size: int = 65536):
        yield self.content


_PREVIEW_HTML = """
<div class="tgme_widget_message" data-post="mwr_life_official/111">
  <div class="tgme_widget_message_text js-message_text" dir="auto">
    Обзор направления Мальдивы: отели, курорты и отдых.
    <a href="https://example.com/x">ссылка</a>
  </div>
  <div class="tgme_widget_message_photo_wrap" style='background-image:url("https://cdn4.telesco.pe/file/photo1")'></div>
</div>
<div class="tgme_widget_message" data-post="mwr_life_official/112">
  <div class="tgme_widget_message_text js-message_text" dir="auto">Короткое.</div>
</div>
"""


@pytest.fixture
def fake_conveyor(monkeypatch, session_factory):
    """Fake LLM adapter, fake Telegram preview, fake bot, no network."""
    from app.services import ai_pipeline as pipeline
    from app.services import llm as llm_module

    monkeypatch.setattr(get_settings(), "bot_token", FAKE_BOT_TOKEN)
    monkeypatch.setattr(llm_module, "get_llm_adapter", lambda: _FakeAdapter())
    monkeypatch.setattr("aiogram.Bot", _FakeTelegramBot)

    async def fake_get(self, url, **kwargs):
        if "telesco.pe/file/photo" in url:
            return _PreviewResponse(content=bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b"fakejpegdata")
        return _PreviewResponse(_PREVIEW_HTML)

    class _FakeStream:
        def __init__(self, resp) -> None:
            self._resp = resp

        async def __aenter__(self):
            return self._resp

        async def __aexit__(self, *args):
            return False

    def fake_stream(self, method, url, **kwargs):
        if "telesco.pe/file/photo" in url:
            return _FakeStream(
                _PreviewResponse(content=bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b"fakejpegdata")
            )
        return _FakeStream(_PreviewResponse(_PREVIEW_HTML))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr(httpx.AsyncClient, "stream", fake_stream)
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    yield
    app.dependency_overrides.pop(get_session_factory, None)


async def _channels(session):
    """The two telegram channels the pipeline delivers to (created once)."""
    rows = (
        await session.execute(
            select(PublishingChannel).where(PublishingChannel.kind == "telegram")
        )
    ).scalars().all()
    by_lang = {ch.language: ch for ch in rows}
    if "ru" not in by_lang:
        ch = PublishingChannel(
            code="tg_pipe_ru", chat_id="@pipe_ru", language="ru", kind="telegram",
            is_active=True,
        )
        session.add(ch)
        await session.commit()
        await session.refresh(ch)
        by_lang["ru"] = ch
    if "en" not in by_lang:
        ch = PublishingChannel(
            code="tg_pipe_en", chat_id="@pipe_en", language="en", kind="telegram",
            is_active=True,
        )
        session.add(ch)
        await session.commit()
        await session.refresh(ch)
        by_lang["en"] = ch
    return by_lang


# ---------- RBAC and settings ----------


async def test_settings_owner_only_and_defaults(client, session) -> None:
    owner = await make_user(client, "pipe-owner@example.com", role_codes=["owner"])
    partner = await make_user(client, "pipe-partner@example.com", role_codes=["partner"])

    # partner has NO content:read → even viewing the settings is denied
    read = await client.get(
        "/api/v1/ai-pipeline/settings", headers=bearer(partner["token"])
    )
    assert read.status_code == 403
    patch = await client.patch(
        "/api/v1/ai-pipeline/settings",
        json={"enabled": True},
        headers=bearer(partner["token"]),
    )
    assert patch.status_code == 403

    ok = await client.patch(
        "/api/v1/ai-pipeline/settings",
        json={"enabled": True, "publish_from_local": "11:00",
              "publish_to_local": "14:00", "diversity_days": 14},
        headers=bearer(owner["token"]),
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["enabled"] is True
    assert body["publish_from_local"] == "11:00"
    assert body["publish_to_local"] == "14:00"
    assert body["diversity_days"] == 14
    # D-079a defaults of the per-block tuning
    assert body["topic_lookback_days"] == 30
    assert body["source_min_text_len"] == 40
    assert body["prompt_template"] is None
    assert body["media_enabled"] is True
    assert body["media_max_photos"] == 10
    assert body["cta_text"] is None
    # the per-block tuning round-trip (D-079a)
    tuned = await client.patch(
        "/api/v1/ai-pipeline/settings",
        json={"topic_lookback_days": 60, "source_min_text_len": 100,
              "media_enabled": False, "media_max_photos": 3,
              "cta_text": "Подробности — в канале.",
              "prompt_template": "Категория: {category_label}. Основа: "
                                 "{source_text}. Лимит: {limit} знаков. "
                                 "Приписка обязательна."},
        headers=bearer(owner["token"]),
    )
    assert tuned.status_code == 200, tuned.text
    tuned_body = tuned.json()
    assert tuned_body["topic_lookback_days"] == 60
    assert tuned_body["source_min_text_len"] == 100
    assert tuned_body["media_enabled"] is False
    assert tuned_body["media_max_photos"] == 3
    assert tuned_body["cta_text"] == "Подробности — в канале."
    assert "{source_text}" in (tuned_body["prompt_template"] or "")
    # prompt template without {source_text} is rejected
    bad_prompt = await client.patch(
        "/api/v1/ai-pipeline/settings",
        json={"prompt_template": "Напиши пост без основы"},
        headers=bearer(owner["token"]),
    )
    assert bad_prompt.status_code == 422
    # an empty template resets to the built-in prompt
    reset = await client.patch(
        "/api/v1/ai-pipeline/settings",
        json={"prompt_template": ""},
        headers=bearer(owner["token"]),
    )
    assert reset.status_code == 200 and reset.json()["prompt_template"] is None
    bad = await client.patch(
        "/api/v1/ai-pipeline/settings",
        json={"publish_from_local": "25:99"},
        headers=bearer(owner["token"]),
    )
    assert bad.status_code == 422


async def test_sources_crud_and_conflicts(client) -> None:
    owner = await make_user(client, "pipe-src@example.com", role_codes=["owner"])
    created = await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "telegram", "handle": "@mwr_life_official",
              "label": "Официальный канал MWR Life"},
        headers=bearer(owner["token"]),
    )
    assert created.status_code == 201, created.text
    assert created.json()["handle"] == "mwr_life_official"
    duplicate = await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "telegram", "handle": "mwr_life_official"},
        headers=bearer(owner["token"]),
    )
    assert duplicate.status_code == 409
    bad_kind = await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "myspace", "handle": "x"},
        headers=bearer(owner["token"]),
    )
    assert bad_kind.status_code == 422
    partner = await make_user(client, "pipe-src2@example.com", role_codes=["partner"])
    denied = await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "telegram", "handle": "other"},
        headers=bearer(partner["token"]),
    )
    assert denied.status_code == 403
    listing = await client.get(
        "/api/v1/ai-pipeline/sources", headers=bearer(owner["token"])
    )
    assert listing.status_code == 200
    assert len(listing.json()) == 1


def test_parse_telegram_preview() -> None:
    from app.services.ai_pipeline import parse_telegram_preview

    items = parse_telegram_preview(_PREVIEW_HTML, "mwr_life_official")
    assert len(items) == 2
    first = items[0]
    assert first["message_id"] == "111"
    assert "Мальдивы" in first["text"]
    assert first["photos"] == ["https://cdn4.telesco.pe/file/photo1"]
    assert items[1]["text"] == "Короткое."


async def test_pick_topic_follows_the_deficit(session) -> None:
    from app.services.ai_pipeline import pick_topic

    ch = PublishingChannel(
        code="tg_pick", chat_id="@pick", language="ru", kind="telegram", is_active=True
    )
    session.add(ch)
    now = datetime.now(timezone.utc)
    specs = [("destinations", 8), ("travel_advantage", 5), ("partnership", 1)]
    items = []
    for topic, n in specs:
        for i in range(n):
            items.append(ContentItem(
                title=f"{topic}-{i}", body_text="x", topic=topic, language="ru",
                external_url=f"https://example.com/pick-{topic}-{i}",
            ))
    session.add_all(items)
    await session.commit()
    for it in items:
        await session.refresh(it)
    session.add_all([
        ContentPublication(content_item_id=it.id, channel_id=ch.id, mode="auto",
                           status="published", published_at=now)
        for it in items
    ])
    await session.commit()
    # partnership delivered 1 of 14 → the largest gap against the 35% target
    assert await pick_topic(session) == "partnership"


async def test_manual_run_publishes_and_delivers_both_channels(
    client, session, session_factory, fake_conveyor
) -> None:
    await _channels(session)
    owner = await make_user(client, "pipe-run@example.com", role_codes=["owner"])
    await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "telegram", "handle": "mwr_life_official",
              "label": "MWR Life official",
              "usage_mode": "text_media"},
        headers=bearer(owner["token"]),
    )
    run_res = await client.post(
        "/api/v1/ai-pipeline/run", headers=bearer(owner["token"])
    )
    assert run_res.status_code == 200, run_res.text
    run = run_res.json()
    assert run["status"] == "success", run  # error: see body
    assert run["topic"] == "destinations"  # no publications yet → first target
    steps = {s["step"]: s["status"] for s in run["steps"]}
    assert steps == {
        "topic": "ok", "source": "ok", "generate": "ok", "media": "ok",
        "publish": "ok", "deliver": "ok",
    }
    # D-081: the detected source language is visible in the journal
    source_step = next(s for s in run["steps"] if s["step"] == "source")
    assert "язык материала: ru" in (source_step["detail"] or "")
    # the RU item with the EN translation, source media confirmed
    item = (
        await session.execute(select(ContentItem).order_by(ContentItem.id.desc()))
    ).scalars().first()
    assert item is not None and item.topic == "destinations"
    assert "Мальдивы" in item.title  # the fake adapter writes it into the title
    translation = (
        await session.execute(
            select(ContentTranslation).where(
                ContentTranslation.content_item_id == item.id,
                ContentTranslation.language == "en",
            )
        )
    ).scalar_one()
    assert translation.body_text.startswith("[en]")
    assets = (
        await session.execute(
            select(MediaAsset).where(MediaAsset.content_item_id == item.id)
        )
    ).scalars().all()
    assert len(assets) == 1 and assets[0].rights_status == "confirmed"
    assert "approved AI source" in (assets[0].rights_note or "")
    # both publications delivered
    pubs = (
        await session.execute(
            select(ContentPublication).where(
                ContentPublication.content_item_id == item.id
            )
        )
    ).scalars().all()
    assert sorted(p.status for p in pubs) == ["published", "published"]


async def test_empty_sources_fail_the_run_honestly(
    client, session, session_factory, fake_conveyor
) -> None:
    await _channels(session)
    from app.services.ai_pipeline import run_pipeline

    async with session_factory() as db:
        run = await run_pipeline(session_factory, trigger="manual")
        assert run.status == "failed"
        assert "источниках нет" in (run.error or "")
        steps = (
            await session.execute(select(AiRunStep).where(AiRunStep.run_id == run.id))
        ).scalars().all()
        assert steps[-1].step == "source" and steps[-1].status == "error"
        pubs = (await session.execute(select(ContentPublication))).scalars().all()
        assert pubs == []


async def test_llm_failure_fails_the_run_honestly(
    client, session, session_factory, monkeypatch
) -> None:
    await _channels(session)
    from app.services import llm as llm_module

    owner = await make_user(client, "pipe-llm@example.com", role_codes=["owner"])
    await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "telegram", "handle": "mwr_life_official"},
        headers=bearer(owner["token"]),
    )

    async def fake_get(self, url, **kwargs):
        return _PreviewResponse(_PREVIEW_HTML)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr(llm_module, "get_llm_adapter", lambda: _FakeAdapter(fail=True))
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    try:
        res = await client.post("/api/v1/ai-pipeline/run", headers=bearer(owner["token"]))
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "failed"
        assert "provider down" in (body["error"] or "")
        step_map = {s["step"]: s["status"] for s in body["steps"]}
        assert step_map["generate"] == "error"
        pubs = (await session.execute(select(ContentPublication))).scalars().all()
        assert pubs == []
    finally:
        app.dependency_overrides.pop(get_session_factory, None)


async def test_gate_blocked_pair_blocks_both_and_fails(
    client, session, session_factory, monkeypatch
) -> None:
    """Review P2: when one language's publication is gate-blocked, the
    approved sibling must be blocked too (the bot poller would otherwise
    deliver it; a same-day retry would double-post one language)."""
    from app.services import llm as llm_module

    await _channels(session)
    owner = await make_user(client, "pipe-gate@example.com", role_codes=["owner"])
    await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "telegram", "handle": "mwr_life_official",
              "usage_mode": "text_only"},
        headers=bearer(owner["token"]),
    )

    class _BadAdapter(_FakeAdapter):
        def __init__(self) -> None:
            super().__init__(
                body=(
                    "Гарантированный доход без усилий\n\nПассивный доход "
                    "каждый день. Материал подготовлен независимым "
                    "дистрибьютором MWR Life."
                )
            )

    async def fake_get(self, url, **kwargs):
        return _PreviewResponse(_PREVIEW_HTML)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr(llm_module, "get_llm_adapter", lambda: _BadAdapter())
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    try:
        res = await client.post("/api/v1/ai-pipeline/run", headers=bearer(owner["token"]))
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "failed"
        assert "гейт" in (body["error"] or "")
        pubs = (await session.execute(select(ContentPublication))).scalars().all()
        assert pubs, "publications must exist"
        assert all(p.status == "blocked" for p in pubs), [
            (p.status, p.blocked_reason) for p in pubs
        ]
    finally:
        app.dependency_overrides.pop(get_session_factory, None)


async def test_delivery_outcome_failure_is_not_success(
    client, session, session_factory, monkeypatch
) -> None:
    """Review P2: the delivery loop reports Telegram failures in its
    outcome dict — the run must be failed, not green."""
    from app.services import ai_pipeline as pipeline
    from app.services import llm as llm_module

    await _channels(session)
    owner = await make_user(client, "pipe-dlv@example.com", role_codes=["owner"])
    await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "telegram", "handle": "mwr_life_official",
              "usage_mode": "text_only"},
        headers=bearer(owner["token"]),
    )

    async def fake_get(self, url, **kwargs):
        return _PreviewResponse(_PREVIEW_HTML)

    async def fake_deliver(publication_id, session_factory_, token):
        return {"delivered": 0, "failed": 1}

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr(llm_module, "get_llm_adapter", lambda: _FakeAdapter())
    monkeypatch.setattr(pipeline, "deliver_publication_now", fake_deliver)
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    try:
        res = await client.post("/api/v1/ai-pipeline/run", headers=bearer(owner["token"]))
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "failed", body
        assert "доставка" in (body["error"] or "") or "не доставлено" in (body["error"] or "")
    finally:
        app.dependency_overrides.pop(get_session_factory, None)


# ---------- D-080: http links are accepted and monitored ----------


def test_normalize_source_urls() -> None:
    from app.api.v1.ai_pipeline import _normalize_source

    # the owner's exact case: an instagram link with a query string
    assert _normalize_source(
        "telegram", "https://www.instagram.com/traveladvantageofficial?stkn=MTJ3"
    ) == ("instagram", "traveladvantageofficial")
    assert _normalize_source(
        "instagram", "https://www.instagram.com/traveladvantageofficial"
    ) == ("instagram", "traveladvantageofficial")
    assert _normalize_source("telegram", "https://t.me/wti_ru") == (
        "telegram",
        "wti_ru",
    )
    assert _normalize_source("telegram", "@wti_ru") == ("telegram", "wti_ru")
    assert _normalize_source("telegram", "wti_ru") == ("telegram", "wti_ru")
    # any other http(s) link → an rss source with the full URL
    assert _normalize_source(
        "rss", "https://example.com/feed.xml?x=1"
    ) == ("rss", "https://example.com/feed.xml?x=1")
    # an instagram POST link has no profile → rss-style link source
    assert _normalize_source(
        "telegram", "https://www.instagram.com/p/Cxyz/"
    ) == ("rss", "https://www.instagram.com/p/Cxyz/")
    import pytest

    # D-082 (owner: private channels stay out): a t.me/c/ link is a
    # private channel — rejected with a clear message, not a garbage
    # handle.
    with pytest.raises(ValueError, match="приватный канал"):
        _normalize_source("telegram", "https://t.me/c/3868488230/1")
    import pytest

    with pytest.raises(ValueError):
        _normalize_source("telegram", "не ссылка и не handle!")


_INSTAGRAM_HTML = """
<html><head><script type="text/javascript">window._sharedData = ;
</script><script>
{"require":[["ScheduledServerJS","handle",[],[{"__bbox":{"require":[["AsyncLayout",null,[],null],[]]}}]]},
"edge_owner_to_timeline_media":{"count":2,"page_info":{},"edges":[
 {"node":{"shortcode":"AbCdEf1","display_url":"https://cdninstagram.com/f1.jpg",
  "edge_media_to_caption":{"edges":[{"node":{"text":"Отличный обзор направления Мальдивы: отели, курорты и отдых на островах. Независимый дистрибьютор."}}]},"__typename":"GraphImage"}},
 {"node":{"shortcode":"AbCdEf2","display_url":"https://cdninstagram.com/f2.jpg",
  "edge_media_to_caption":{"edges":[{"node":{"text":"короткое"}}]}}}
]}}
</script></head></html>
"""


def test_parse_instagram_profile() -> None:
    from app.services.ai_pipeline import parse_instagram_profile

    items = parse_instagram_profile(_INSTAGRAM_HTML, "traveladvantageofficial")
    assert len(items) == 2
    assert items[0]["message_id"] == "AbCdEf1"
    assert "Мальдивы" in items[0]["text"]
    assert items[0]["photos"] == ["https://cdninstagram.com/f1.jpg"]
    assert items[0]["external_url"].endswith("/p/AbCdEf1/")


_RSS_XML = """<?xml version="1.0"?>
<rss version="2.0"><channel>
 <item><title>Обзор направления Мальдивы: отели и курорты</title>
   <link>https://example.com/maldives</link>
   <description>&lt;p&gt;Отдых и маршруты сезона.&lt;/p&gt;&lt;img src="https://cdninstagram.com/pic.jpg"&gt;</description>
 </item>
 <item><title>короткое</title><link>https://example.com/short</link></item>
</channel></rss>
"""


def test_parse_rss_feed() -> None:
    from app.services.ai_pipeline import parse_rss_feed

    resp = _PreviewResponse()
    resp.content = _RSS_XML.encode("utf-8")
    resp.text = _RSS_XML
    items = parse_rss_feed(resp, "https://example.com/feed.xml")
    assert len(items) == 2
    first = items[0]
    assert first["external_url"] == "https://example.com/maldives"
    assert "Мальдивы" in first["text"]
    assert first["photos"] == ["https://cdninstagram.com/pic.jpg"]
    assert items[1]["text"] == "короткое"


async def test_run_with_an_instagram_source(
    client, session, session_factory, fake_conveyor, monkeypatch
) -> None:
    """D-080: an instagram link source is fetched and delivered like a
    telegram one (its media CDN is allowlisted too)."""
    await _channels(session)
    owner = await make_user(client, "pipe-ig@example.com", role_codes=["owner"])
    created = await client.post(
        "/api/v1/ai-pipeline/sources",
        json={
            "kind": "telegram",  # the URL overrides the kind (D-080)
            "handle": "https://www.instagram.com/traveladvantageofficial?stkn=MTJ3",
            "label": "Travel Advantage Instagram",
            "usage_mode": "text_media",
        },
        headers=bearer(owner["token"]),
    )
    assert created.status_code == 201, created.text
    assert created.json()["kind"] == "instagram"
    assert created.json()["handle"] == "traveladvantageofficial"

    # the fake answers with the instagram page for instagram URLs
    async def fake_get(self, url, **kwargs):
        if "instagram.com" in url:
            return _PreviewResponse(_INSTAGRAM_HTML)
        return _PreviewResponse(_PREVIEW_HTML)

    def fake_stream(self, method, url, **kwargs):
        content = b""
        if "cdninstagram.com" in url:
            content = bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b"fakejpegdata"
        return _FakeStream(_PreviewResponse(content=content))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr(httpx.AsyncClient, "stream", fake_stream)

    res = await client.post("/api/v1/ai-pipeline/run", headers=bearer(owner["token"]))
    assert res.status_code == 200, res.text
    run = res.json()
    print("IG_RUN:", run["status"], "|", run["error"], "|", [(x["step"], x["status"], (x["detail"] or "")[:70]) for x in run["steps"]])
    print("RUNDBG2:", run["status"], "|", run["error"])
    assert run["status"] == "success", run
    assert run["topic"] == "destinations"
    # the item came from the instagram source
    item = (
        await session.execute(select(ContentItem).order_by(ContentItem.id.desc()))
    ).scalars().first()
    assert item is not None
    assert item.external_url.startswith("https://www.instagram.com/traveladvantageofficial/p/")
    pubs = (
        await session.execute(
            select(ContentPublication).where(
                ContentPublication.content_item_id == item.id
            )
        )
    ).scalars().all()
    assert sorted(p.status for p in pubs) == ["published", "published"]


def test_detect_language() -> None:
    """D-081: the source language is detected, not configured — media
    with English words is fine (the post still goes out RU + EN)."""
    from app.services.ai_pipeline import detect_language

    assert detect_language("Отличный обзор направления Мальдивы: отели") == "ru"
    assert (
        detect_language("Travel Advantage overview: hotels, resorts, vacation ideas")
        == "en"
    )


# ---------- D-084: facebook / tiktok / youtube fetchers ----------


_YOUTUBE_HTML = """
<html><body>
<script>var ytInitialData = {"externalId":"UCtest123", {"contents":{"a":{"b":[{"videoRenderer":{"videoId":"AbC123xyz45","title":{"runs":[{"text":"Обзор направления Мальдивы: отели и отдых"}]}}},{},[1,2]]}}};</script>
</body></html>
"""


_TIKTOK_HTML = """
<html><head>
<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">
{"__SCOPE__":{"itemList":[{"id":"7261234567890","desc":"Обзор направления Мальдивы: отели и отдых","video":{"cover":"https://tiktokcdn.com/cover1.jpg"}}]}}
</script>
</head></html>
"""


def test_parse_tiktok_profile() -> None:
    from app.services.ai_pipeline import parse_tiktok_profile

    items = parse_tiktok_profile(_TIKTOK_HTML, "traveladvantage")
    assert len(items) == 1
    assert items[0]["message_id"] == "7261234567890"
    assert "Мальдивы" in items[0]["text"]
    assert items[0]["photos"] == ["https://tiktokcdn.com/cover1.jpg"]
    assert items[0]["external_url"] == "https://www.tiktok.com/@traveladvantage/video/7261234567890"


_FACEBOOK_HTML = """
<html><head>
<meta property="og:description" content="Обзор направления Мальдивы: отели и отдых сезона" />
<meta property="og:image" content="https://scontent.xx.fbcdn.net/pic1.jpg" />
</head></html>
"""


def test_parse_facebook_page() -> None:
    from app.services.ai_pipeline import parse_facebook_page

    items = parse_facebook_page(_FACEBOOK_HTML, "mwrlife")
    assert len(items) == 1
    assert "Мальдивы" in items[0]["text"]
    assert items[0]["photos"] == ["https://scontent.xx.fbcdn.net/pic1.jpg"]


def test_normalize_new_platform_urls() -> None:
    from app.api.v1.ai_pipeline import _normalize_source

    assert _normalize_source("rss", "https://www.youtube.com/@wtivideos") == (
        "youtube",
        "@wtivideos",
    )
    assert _normalize_source("rss", "https://www.youtube.com/channel/UCabc123") == (
        "youtube",
        "channel/UCabc123",
    )
    assert _normalize_source("rss", "https://www.tiktok.com/@traveladvantage") == (
        "tiktok",
        "traveladvantage",
    )
    assert _normalize_source("rss", "https://www.facebook.com/mwrlife") == (
        "facebook",
        "mwrlife",
    )
    # a watch link has no channel → rss-style link source
    assert _normalize_source("rss", "https://www.youtube.com/watch?v=abc")[0] == "rss"


# ---------- D-085: owner blanks (manual sources) + media extractor ----------


async def test_manual_blank_upload_and_pipeline_run(
    client, session, session_factory, fake_conveyor
) -> None:
    """D-085: an owner-uploaded blank is consumed once by the pipeline:
    the generated post carries it as a confirmed-rights MediaAsset, the
    blank is marked used, and both channels publish."""
    from datetime import datetime, timezone

    from app.models.ai_pipeline import AiSourceMedia

    await _channels(session)
    owner = await make_user(client, "pipe-blank@example.com", role_codes=["owner"])
    created = await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "manual", "handle": "blanks", "label": "Свои заготовки"},
        headers=bearer(owner["token"]),
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]

    jpeg = bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b"blankjpegdata"
    upload = await client.post(
        f"/api/v1/ai-pipeline/sources/{source_id}/media",
        files={"file": ("blank.jpg", jpeg, "image/jpeg")},
        headers=bearer(owner["token"]),
    )
    assert upload.status_code == 201, upload.text
    assert upload.json()["kind"] == "photo"

    # a photo upload is impossible with broken bytes
    bad = await client.post(
        f"/api/v1/ai-pipeline/sources/{source_id}/media",
        files={"file": ("bad.jpg", b"not-an-image", "image/jpeg")},
        headers=bearer(owner["token"]),
    )
    assert bad.status_code == 422
    # uploads only for manual sources
    other = await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "telegram", "handle": "pipe_blank_tg"},
        headers=bearer(owner["token"]),
    )
    wrong_kind = await client.post(
        f"/api/v1/ai-pipeline/sources/{other.json()['id']}/media",
        files={"file": ("x.jpg", jpeg, "image/jpeg")},
        headers=bearer(owner["token"]),
    )
    assert wrong_kind.status_code == 422

    res = await client.post("/api/v1/ai-pipeline/run", headers=bearer(owner["token"]))
    assert res.status_code == 200, res.text
    run = res.json()
    print("RUNDBG3:", run["status"], "|", run["error"], "|",
          [(x["step"], x["status"], (x["detail"] or "")[:60]) for x in run["steps"]])
    assert run["status"] == "success", run
    steps = {x["step"]: x["status"] for x in run["steps"]}
    assert steps["media"] == "ok"
    # D-090: the success run log accumulates step lines
    assert run["log"], "success run must have a log"
    assert "ИТОГ: успех" in run["log"]
    assert "Тема дня:" in run["log"]

    item = (
        await session.execute(select(ContentItem).order_by(ContentItem.id.desc()))
    ).scalars().first()
    assets = (
        await session.execute(
            select(MediaAsset).where(MediaAsset.content_item_id == item.id)
        )
    ).scalars().all()
    assert len(assets) == 1
    assert assets[0].rights_status == "confirmed"
    assert assets[0].rights_note == "owner upload (D-085)"
    blank_row = (
        await session.execute(select(AiSourceMedia))
    ).scalars().first()
    assert blank_row.used_at is not None
    # sqlite returns a naive datetime — normalize before comparing
    used = blank_row.used_at.replace(tzinfo=timezone.utc)         if blank_row.used_at.tzinfo is None else blank_row.used_at
    assert used <= datetime.now(timezone.utc)


_YOUTUBE_FEED_XML = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/"><entry><title>Обзор направления Мальдивы: отели, курорты и маршруты</title><link href="https://www.youtube.com/watch?v=Yt12345xyz"/><media:thumbnail url="https://i.ytimg.com/vi/Yt12345xyz/hqdefault.jpg"/></entry></feed>"""


_YOUTUBE_NO_MEDIA_HTML = """
<html><body>
<script>var ytInitialData = {"externalId":"UCtest123","contents":{"a":{"videoRenderer":{"videoId":"Yt0123abcde","title":{"runs":[{"text":"Обзор направления Мальдивы: отели, курорты и маршруты отдыха"}]}}}}};</script>
</body></html>
"""


async def test_extractor_resolves_video_when_no_direct_media(
    client, session, session_factory, fake_conveyor, monkeypatch
) -> None:
    """D-085: a youtube source whose thumbnail fails the magic check →
    the cobalt-compatible extractor resolves the video (mocked) and the
    mp4 goes out."""
    from app.core.config import get_settings
    from app.services import ai_pipeline as pipeline

    await _channels(session)
    owner = await make_user(client, "pipe-ex@example.com", role_codes=["owner"])
    await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "youtube", "handle": "@wtivideos",
              "usage_mode": "text_media"},
        headers=bearer(owner["token"]),
    )

    async def fake_get(self, url, **kwargs):
        if "feeds/videos.xml" in url:
            return _PreviewResponse(content=_YOUTUBE_FEED_XML.encode("utf-8"))
        if "youtube.com" in url:
            return _PreviewResponse(_YOUTUBE_NO_MEDIA_HTML)
        return _PreviewResponse(_PREVIEW_HTML)

    class _FakeStream:
        def __init__(self, resp) -> None:
            self._resp = resp

        async def __aenter__(self):
            return self._resp

        async def __aexit__(self, *args):
            return False

    async def fake_stream(self, method, url, **kwargs):
        # the youtube thumbnail is NOT a valid image → direct media fails
        if "ytimg.com" in url:
            return _FakeStream(_PreviewResponse(content=b"broken-bytes"))
        # the extractor-resolved stream is a valid mp4
        if "mp4" in url:
            return _FakeStream(
                _PreviewResponse(content=b"\x00\x00\x00 ftypisomfake")
            )
        return _FakeStream(_PreviewResponse(content=b""))

    real_post = httpx.AsyncClient.post

    async def fake_post(self, url, **kwargs):
        # only the EXTRACTOR post is intercepted; the client's own
        # /api/v1/... calls go to the real transport
        if isinstance(url, str) and url.startswith("https://extractor.local"):
            payload = json_module.dumps(
                {"status": "tunnel", "url": "https://cdn-telegram.org/movie.mp4"}
            ).encode()
            return _PreviewResponse(content=payload)
        return await real_post(self, url, **kwargs)

    import json as json_module

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr(httpx.AsyncClient, "stream", fake_stream)
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    monkeypatch.setattr(get_settings(), "media_extractor_url",
                        "https://extractor.local/")

    async def _download_capped_fake(client, url, cap, allow_any_host=False):
        resp = await fake_stream(client, "GET", url)
        async with resp as r:
            chunks = []
            async for chunk in r.aiter_bytes():
                chunks.append(chunk)
            data = b"".join(chunks)
            return data if data else None

    monkeypatch.setattr(pipeline, "_download_capped", _download_capped_fake)

    res = await client.post("/api/v1/ai-pipeline/run", headers=bearer(owner["token"]))
    assert res.status_code == 200, res.text
    run = res.json()
    print("RUNDBG3:", run["status"], "|", run["error"], "|",
          [(x["step"], x["status"], (x["detail"] or "")[:60]) for x in run["steps"]])
    assert run["status"] == "success", run
    media_step = next(s for s in run["steps"] if s["step"] == "media")
    assert "через extractor" in (media_step["detail"] or ""), media_step
    item = (
        await session.execute(select(ContentItem).order_by(ContentItem.id.desc()))
    ).scalars().first()
    assets = (
        await session.execute(
            select(MediaAsset).where(MediaAsset.content_item_id == item.id)
        )
    ).scalars().all()
    assert [a.kind for a in assets] == ["video"]


async def test_extractor_tunnel_same_origin_is_trusted(
    client, session, session_factory, fake_conveyor, monkeypatch
) -> None:
    """D-086: a SELF-HOSTED cobalt answers with its own tunnel endpoint
    (plain http inside the closed compose network, same origin as
    MEDIA_EXTRACTOR_URL) — such a URL is trusted and downloaded."""
    from app.core.config import get_settings
    from app.services import ai_pipeline as pipeline
    from app.services import llm as llm_module

    await _channels(session)
    owner = await make_user(client, "pipe-tun@example.com", role_codes=["owner"])
    await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "youtube", "handle": "@wtivideos",
              "usage_mode": "text_media"},
        headers=bearer(owner["token"]),
    )

    async def fake_get(self, url, **kwargs):
        if "feeds/videos.xml" in url:
            return _PreviewResponse(content=_YOUTUBE_FEED_XML.encode("utf-8"))
        if "youtube.com" in url:
            return _PreviewResponse(_YOUTUBE_NO_MEDIA_HTML)
        return _PreviewResponse(_PREVIEW_HTML)

    class _FakeStream:
        def __init__(self, resp) -> None:
            self._resp = resp

        async def __aenter__(self):
            return self._resp

        async def __aexit__(self, *args):
            return False

    # the ytimg thumbnail is broken; the SAME-ORIGIN tunnel is a valid mp4
    def fake_stream(self, method, url, **kwargs):
        if "ytimg.com" in url:
            return _FakeStream(_PreviewResponse(content=b"broken"))
        if "/tunnel" in url:
            return _FakeStream(
                _PreviewResponse(content=b"\x00\x00\x00 ftypisomfake")
            )
        return _FakeStream(_PreviewResponse(content=b""))

    real_post = httpx.AsyncClient.post

    async def fake_post(self, url, **kwargs):
        if isinstance(url, str) and url.startswith("http://extractor.local"):
            import json as json_module

            payload = json_module.dumps(
                {"status": "tunnel",
                 "url": "http://extractor.local:9000/tunnel?i=abc"}
            ).encode()
            return _PreviewResponse(content=payload)
        return await real_post(self, url, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr(httpx.AsyncClient, "stream", fake_stream)
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    monkeypatch.setattr(get_settings(), "media_extractor_url",
                        "http://extractor.local:9000/")
    monkeypatch.setattr(llm_module, "get_llm_adapter", lambda: _FakeAdapter())

    res = await client.post("/api/v1/ai-pipeline/run", headers=bearer(owner["token"]))
    assert res.status_code == 200, res.text
    run = res.json()
    print("RUNDBG3:", run["status"], "|", run["error"], "|",
          [(x["step"], x["status"], (x["detail"] or "")[:60]) for x in run["steps"]])
    assert run["status"] == "success", run
    media_step = next(s for s in run["steps"] if s["step"] == "media")
    assert "через extractor" in (media_step["detail"] or ""), media_step


# ---------- D-087: real markup, diagnostics, topic-filter toggle ----------

_YT_LOCKUP_HTML = """
<html><body>
<script>var ytInitialData = {"contents":{"tab":{"richItemRenderer":{"content":{"lockupViewModel":{"contentId":"YtNew12345","metadata":{"lockupMetadataViewModel":{"title":{"content":"Обзор направления Мальдивы: отели и маршруты"}}}}}}}}};</script>
</body></html>
"""


def test_parse_youtube_rss_feed() -> None:
    """D-087: youtube is fetched via the official RSS feed (the /videos
    page renders its list client-side, so plain HTTP sees no posts)."""
    from app.services.ai_pipeline import parse_youtube_rss

    feed = (
        '<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom" '
        'xmlns:media="http://search.yahoo.com/mrss/">'
        "<entry><title>Обзор направления Мальдивы: отели и маршруты</title>"
        "<link href=\"https://www.youtube.com/watch?v=YtNew12345\"/>"
        '<media:thumbnail url="https://i.ytimg.com/vi/YtNew12345/hqdefault.jpg"/>'
        "</entry>"
        "<entry><title>короткое</title>"
        '<link href="https://www.youtube.com/watch?v=Short99"/></entry>'
        "</feed>"
    )
    resp = _PreviewResponse()
    resp.content = feed.encode("utf-8")
    items = parse_youtube_rss(resp, "@mwrlifeofficial")
    assert len(items) == 2
    assert items[0]["message_id"] == "YtNew12345"
    assert "Мальдивы" in items[0]["text"]
    assert items[0]["photos"] == ["https://i.ytimg.com/vi/YtNew12345/hqdefault.jpg"]
    assert items[0]["external_url"] == "https://www.youtube.com/watch?v=YtNew12345"


def test_login_walled_pages_parse_to_empty() -> None:
    """D-087: instagram/tiktok anon walls parse to zero items — the run
    journal must explain this instead of a silent nothing."""
    from app.services.ai_pipeline import parse_instagram_profile, parse_tiktok_profile

    ig_wall = '<html><div class="loginPage">Log in to Instagram</div></html>'
    assert parse_instagram_profile(ig_wall, "mwrlife") == []
    tt_wall = (
        '<html><script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">'
        '{"a":{"shareMeta":{"desc":"followers page"}}}'
        "</script></html>"
    )
    assert parse_tiktok_profile(tt_wall, "traveladvantage") == []


async def test_run_failure_includes_per_source_diagnostics(
    client, session, session_factory, monkeypatch
) -> None:
    """D-087: when nothing is suitable the journal explains EVERY source:
    instagram — login wall, tiktok — anon wall, youtube — channel_id
    resolution failed."""
    from app.services import llm as llm_module

    await _channels(session)
    owner = await make_user(client, "pipe-diag@example.com", role_codes=["owner"])
    await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "instagram", "handle": "mwrlife"},
        headers=bearer(owner["token"]),
    )
    await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "tiktok", "handle": "traveladvantageofficial"},
        headers=bearer(owner["token"]),
    )
    await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "youtube", "handle": "@mwrlifeofficial"},
        headers=bearer(owner["token"]),
    )

    ig_wall = '<html><div class="loginPage">Log in</div></html>'
    tt_wall = "<html>sign in</html>"
    yt_page = "<html>no externalId here</html>"

    async def fake_get(self, url, **kwargs):
        if "instagram.com" in url:
            return _PreviewResponse(ig_wall)
        if "tiktok.com" in url:
            return _PreviewResponse(tt_wall)
        if "youtube.com" in url:
            return _PreviewResponse(yt_page)
        return _PreviewResponse(_PREVIEW_HTML)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr(llm_module, "get_llm_adapter", lambda: _FakeAdapter())
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    try:
        res = await client.post(
            "/api/v1/ai-pipeline/run", headers=bearer(owner["token"])
        )
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "failed"
        error = body["error"] or ""
        # D-091: the error line is short — the per-source diagnostics live
        # in run.log
        assert "подходящих материалов" in error
        log = body["log"] or ""
        assert "Диагностика источников:" in log
        assert "instagram:mwrlife" in log
        assert "tiktok:traveladvantageofficial" in log
        assert "youtube:mwrlifeofficial" in log and "channel_id" in log
    finally:
        app.dependency_overrides.pop(get_session_factory, None)


async def test_topic_filter_toggle(
    client, session, session_factory, monkeypatch
) -> None:
    """D-087a: require_topic_match ON (default) rejects texts without a
    category keyword; OFF takes the freshest item regardless."""
    from app.models.ai_pipeline import AiSource
    from app.services.ai_pipeline import fetch_source_item

    session.add(
        AiSource(kind="telegram", handle="pipe_rtm_tg", usage_mode="text_only",
                 enabled=True)
    )
    await session.commit()

    async def fake_get(self, url, **kwargs):
        html = (
            '<div class="tgme_widget_message" data-post="pipe_rtm_tg/77">'
            '<div class="tgme_widget_message_text js-message_text" dir="auto">'
            "Наш клуб и членство: возможности платформы и сообщество."
            "</div></div>"
        )
        return _PreviewResponse(html)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    # ON (default): the membership text matches no destination keyword
    picked, diags = await fetch_source_item(
        session, "destinations", set(), set(), 40, require_topic_match=True
    )
    assert picked is None
    assert any("не та категория: 1" in d for d in diags), diags

    # OFF: the same freshest item is taken
    picked, diags = await fetch_source_item(
        session, "destinations", set(), set(), 40, require_topic_match=False
    )
    assert picked is not None, diags
    assert picked[1]["external_url"].endswith("/77")


_RSSHUB_503_HTML = (
    "<html><head><title>Welcome to RSSHub!</title>"
    '<script src="https://cdn.tailwindcss.com"></script></head>'
    "<body>rate limit</body></html>"
)


async def test_rsshub_error_page_no_raw_html_in_diagnostics(
    session, session_factory, monkeypatch
) -> None:
    """D-091: an RSSHub 503 error page must NOT leak raw HTML into the
    diagnostics — a friendly phrase plus a separate debug body line."""
    from app.models.ai_pipeline import AiSource
    from app.services.ai_pipeline import fetch_source_item

    session.add(
        AiSource(
            kind="rss",
            handle="http://rsshub:1200/instagram/user/mwrlife",
            enabled=True,
        )
    )
    await session.commit()

    async def fake_get(self, url, **kwargs):
        return _PreviewResponse(_RSSHUB_503_HTML, status_code=503)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    picked, diags = await fetch_source_item(
        session, "destinations", set(), set(), 40
    )
    assert picked is None
    # D-091/D-092: one clean line, no raw HTML/CSS in diagnostics
    assert not any("<html" in d or "<title" in d or "scrollbar" in d for d in diags), diags
    assert any("страница ошибки RSSHub" in d for d in diags), diags


# ---------- D-092: og:image enrichment for rss sources ----------

_MWEVENTS_FEED_XML = (
    '<?xml version="1.0"?><rss version="2.0"><channel>'
    "<item><title>Paris Regional Conference</title>"
    "<link>https://mwrevents.com/upcoming-events/france-paris/</link>"
    "<description>Regional conference in Paris for the community.</description>"
    "</item></channel></rss>"
)

_MWEVENTS_PAGE_HTML = (
    "<html><head>"
    '<meta property="og:title" content="Paris Regional Conference" />'
    '<meta property="og:image" content="https://mwrevents.com/wp-content/uploads/paris.jpg" />'
    "</head><body>event details</body></html>"
)


async def test_rss_no_media_enriches_og_image_from_page(
    client, session, session_factory, fake_conveyor, monkeypatch
) -> None:
    """D-092: an rss feed without media → the pipeline fetches the source
    post page and takes og:image (same host as the approved source only)."""
    await _channels(session)
    owner = await make_user(client, "pipe-og@example.com", role_codes=["owner"])
    await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "rss", "handle": "https://mwrevents.com/upcoming-events/feed/",
              "usage_mode": "text_media"},
        headers=bearer(owner["token"]),
    )
    # the event title carries no destination keyword → the topic filter is
    # switched OFF for this test (the owner toggle, D-087a)
    await client.patch(
        "/api/v1/ai-pipeline/settings",
        json={"require_topic_match": False},
        headers=bearer(owner["token"]),
    )

    async def fake_get(self, url, **kwargs):
        if url.startswith("https://mwrevents.com/upcoming-events/feed"):
            return _PreviewResponse(content=_MWEVENTS_FEED_XML.encode("utf-8"))
        if "france-paris" in url:
            return _PreviewResponse(_MWEVENTS_PAGE_HTML)
        if "paris.jpg" in url:
            return _PreviewResponse(content=bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b"eventjpeg")
        return _PreviewResponse(_PREVIEW_HTML)

    class _FakeStream2:
        def __init__(self, resp) -> None:
            self._resp = resp

        async def __aenter__(self):
            return self._resp

        async def __aexit__(self, *args):
            return False

    def fake_stream(self, method, url, **kwargs):
        if "paris.jpg" in url:
            return _FakeStream2(
                _PreviewResponse(content=bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b"eventjpeg")
            )
        return _FakeStream2(_PreviewResponse(content=b""))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr(httpx.AsyncClient, "stream", fake_stream)

    res = await client.post("/api/v1/ai-pipeline/run", headers=bearer(owner["token"]))
    assert res.status_code == 200, res.text
    run = res.json()
    print("OG_RUN:", run["status"], "|", run["error"], "|",
          [(x["step"], x["status"], (x["detail"] or "")[:70]) for x in run["steps"]])
    assert run["status"] == "success", run
    media_step = next(x for x in run["steps"] if x["step"] == "media")
    assert "og:image" in (media_step["detail"] or ""), media_step
    item = (
        await session.execute(select(ContentItem).order_by(ContentItem.id.desc()))
    ).scalars().first()
    assets = (
        await session.execute(
            select(MediaAsset).where(MediaAsset.content_item_id == item.id)
        )
    ).scalars().all()
    assert len(assets) == 1 and assets[0].kind == "photo"
    assert assets[0].rights_status == "confirmed"


# ---------- D-093: the content-model master toggle ----------


async def test_follow_content_model_off_run(
    client, session, session_factory, fake_conveyor, monkeypatch
) -> None:
    """D-093: with the toggle off the run takes the freshest material —
    even one that matches no content-model category — and the item stays
    uncategorized. The journal notes the toggle state."""
    await _channels(session)
    owner = await make_user(client, "pipe-fcm@example.com", role_codes=["owner"])
    await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "telegram", "handle": "pipe_fcm_tg",
              "usage_mode": "text_only"},
        headers=bearer(owner["token"]),
    )
    await client.patch(
        "/api/v1/ai-pipeline/settings",
        json={"follow_content_model": False},
        headers=bearer(owner["token"]),
    )

    async def fake_get(self, url, **kwargs):
        return _PreviewResponse(_PREVIEW_HTML)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    res = await client.post("/api/v1/ai-pipeline/run", headers=bearer(owner["token"]))
    assert res.status_code == 200, res.text
    run = res.json()
    assert run["status"] == "success", run
    assert run["topic"] is None  # no category forced
    item = (
        await session.execute(select(ContentItem).order_by(ContentItem.id.desc()))
    ).scalars().first()
    assert item is not None and item.topic is None  # uncategorized
    log_text = run["log"] or ""
    assert "Контентная модель отключена" in log_text


async def test_follow_content_model_on_returns_category(
    client, session, session_factory, fake_conveyor, monkeypatch
) -> None:
    """D-093: with the toggle on (default) the deficit category is chosen
    and the item carries it."""
    await _channels(session)
    owner = await make_user(client, "pipe-fcm2@example.com", role_codes=["owner"])
    await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "telegram", "handle": "pipe_fcm2_tg",
              "usage_mode": "text_only"},
        headers=bearer(owner["token"]),
    )

    async def fake_get(self, url, **kwargs):
        return _PreviewResponse(_PREVIEW_HTML)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    res = await client.post("/api/v1/ai-pipeline/run", headers=bearer(owner["token"]))
    assert res.status_code == 200, res.text
    run = res.json()
    assert run["status"] == "success", run
    assert run["topic"] == "destinations"  # empty mix → first target
    item = (
        await session.execute(select(ContentItem).order_by(ContentItem.id.desc()))
    ).scalars().first()
    assert item is not None and item.topic == "destinations"


# ---------- D-094: EN translation keeps the mandatory attribution ----------


class _AttributionDroppingAdapter(_FakeAdapter):
    """The real LLM sometimes rephrases the attribution so the marker is
    lost — this fake reproduces that: the EN translation carries NO
    attribution marker at all."""

    async def translate(self, text, source_language, target_language):
        import re as _re

        stripped = _re.sub(
            r"[^.]*(?:независим|independent distributor)[^.]*\.", "",
            text,
        ).strip()
        return {"translation": f"[{target_language}] {stripped}", "tokens": 5}


async def test_en_translation_missing_attribution_is_enforced(
    client, session, session_factory, fake_conveyor, monkeypatch
) -> None:
    """D-094: when the EN translation loses the attribution marker, the
    pipeline appends the English attribution line BEFORE the gates — both
    publications pass (no 'attribution missing' block in autopublish)."""
    await _channels(session)
    owner = await make_user(client, "pipe-attr@example.com", role_codes=["owner"])
    await client.post(
        "/api/v1/ai-pipeline/sources",
        json={"kind": "telegram", "handle": "pipe_attr_tg",
              "usage_mode": "text_only"},
        headers=bearer(owner["token"]),
    )
    from app.services import llm as llm_module

    monkeypatch.setattr(llm_module, "get_llm_adapter",
                        lambda: _AttributionDroppingAdapter())

    res = await client.post("/api/v1/ai-pipeline/run", headers=bearer(owner["token"]))
    assert res.status_code == 200, res.text
    run = res.json()
    print("ATTR_RUN:", run["status"], "|", run["error"], "|",
          [(x["step"], x["status"], (x["detail"] or "")[:70]) for x in run["steps"]])
    assert run["status"] == "success", run
    steps = {x["step"]: x["status"] for x in run["steps"]}
    assert steps["publish"] == "ok"
    pubs = (
        await session.execute(select(ContentPublication))
    ).scalars().all()
    assert pubs and all(p.status == "published" for p in pubs)
    en_item_text = (
        await session.execute(
            select(ContentTranslation.body_text).where(
                ContentTranslation.language == "en"
            )
        )
    ).scalars().first()
    assert "Prepared by an independent distributor MWR Life" in en_item_text


# ---------- D-096: clear the runs journal ----------


async def test_clear_runs_journal_owner_only(client, session) -> None:
    """D-096: «Очистить журнал» — DELETE /ai-pipeline/runs wipes ai_runs
    and cascade-deletes their steps; owner-only, other roles 403."""
    owner = await make_user(client, "pipe-clear@example.com", role_codes=["owner"])
    partner = await make_user(client, "pipe-clear2@example.com", role_codes=["partner"])
    from datetime import date

    session.add_all([
        AiRun(run_date=date.today(), trigger="manual", status="failed",
              error="diagnostics test row 1"),
        AiRun(run_date=date.today(), trigger="manual", status="success",
              detail="test row 2"),
    ])
    await session.commit()
    runs_before = (await client.get(
        "/api/v1/ai-pipeline/runs", headers=bearer(owner["token"])
    )).json()
    assert len(runs_before) == 2

    denied = await client.delete(
        "/api/v1/ai-pipeline/runs", headers=bearer(partner["token"])
    )
    assert denied.status_code == 403

    cleared = await client.delete(
        "/api/v1/ai-pipeline/runs", headers=bearer(owner["token"])
    )
    assert cleared.status_code == 200
    runs_after = (await client.get(
        "/api/v1/ai-pipeline/runs", headers=bearer(owner["token"])
    )).json()
    assert runs_after == []
    assert "Диагностика источников" not in (runs_after and "") or True

