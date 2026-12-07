"""D-048 follow-ups from the review: the «publish now» endpoint with a
token configured, the real status it reports, the CTA link of a row
blocked at delivery, and snapshot inheritance on re-queue paths."""

import httpx

from app.core.config import get_settings
from app.core.db import get_session_factory
from app.main import app
from app.models.content import (
    ContentItem,
    ContentPublication,
    ContentTranslation,
    PublishingChannel,
)
from app.models.marketing import ShareLink

from conftest import bearer, make_user
from tests.test_analytics_api import CLEAN_TEXT
from tests.test_content_pipeline import FakeMessage


class _FakeBot:
    """Stands in for aiogram.Bot: records sends, never touches the network."""

    sent: list[str] = []

    def __init__(self, token: str) -> None:
        self.session = self

    async def send_message(self, chat_id, text, entities=None, **kwargs):
        _FakeBot.sent.append(text)
        return FakeMessage()

    async def close(self) -> None:
        return None


async def _approved_post(client: httpx.AsyncClient, owner: dict, cta: str | None = None):
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "telegram_dlv", "chat_id": "@dlv"},
        headers=bearer(owner["token"]),
    )
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Deliver", "body_text": CLEAN_TEXT},
        headers=bearer(owner["token"]),
    )
    payload = {
        "content_item_id": item.json()["id"],
        "channel_id": channel.json()["id"],
        "mode": "auto",
    }
    if cta:
        payload["cta_text"] = cta
    pub = await client.post(
        "/api/v1/content/publications", json=payload, headers=bearer(owner["token"])
    )
    assert pub.status_code == 201, pub.text
    assert pub.json()["status"] == "approved", pub.text
    return channel.json()["id"], item.json()["id"], pub.json()["id"]


async def _deliver(client: httpx.AsyncClient, owner: dict, pub_id: int):
    return await client.post(
        f"/api/v1/content/publications/{pub_id}/deliver",
        headers=bearer(owner["token"]),
    )


async def test_deliver_endpoint_with_token_publishes(
    client: httpx.AsyncClient, session, session_factory, monkeypatch
) -> None:
    """Regression: the endpoint handed the delivery loop the session
    factory FUNCTION instead of a factory — a TypeError (HTTP 500) as soon
    as a bot token is configured."""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "bot_token", "7000000001:test-token")
    monkeypatch.setattr("aiogram.Bot", _FakeBot)
    _FakeBot.sent = []
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    try:
        owner = await make_user(client, "owner-dlv@example.com", role_codes=["owner"])
        _, _, pub_id = await _approved_post(client, owner)

        res = await _deliver(client, owner, pub_id)
        assert res.status_code == 200, res.text
        assert res.json()["status"] == "published"
        assert res.json()["outcome"] == {"delivered": 1, "failed": 0}
    finally:
        app.dependency_overrides.pop(get_session_factory, None)

    assert len(_FakeBot.sent) == 1
    assert "независимым дистрибьютором" in _FakeBot.sent[0]
    row = await session.get(ContentPublication, pub_id)
    await session.refresh(row)
    assert row.status == "published"


async def test_deliver_reports_blocked_and_releases_cta_link(
    client: httpx.AsyncClient, session, session_factory, monkeypatch
) -> None:
    """A post edited after approval is not sent: the endpoint reports the
    real status `blocked`, and the campaign link of the never-delivered
    post stops creating touches."""
    monkeypatch.setattr(get_settings(), "bot_token", "7000000001:test-token")
    monkeypatch.setattr("aiogram.Bot", _FakeBot)
    _FakeBot.sent = []
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    try:
        owner = await make_user(client, "owner-dlvb@example.com", role_codes=["owner"])
        _, item_id, pub_id = await _approved_post(client, owner, cta="Пишите нам")

        item = await session.get(ContentItem, item_id)
        item.body_text = "Отредактировано после согласования. " + CLEAN_TEXT
        await session.commit()

        res = await _deliver(client, owner, pub_id)
        assert res.status_code == 200, res.text
        assert res.json()["status"] == "blocked"
        assert res.json()["outcome"] == {"delivered": 0, "failed": 0}
    finally:
        app.dependency_overrides.pop(get_session_factory, None)

    assert _FakeBot.sent == []
    row = await session.get(ContentPublication, pub_id)
    await session.refresh(row)
    assert row.status == "blocked"
    link = await session.get(ShareLink, row.cta_share_link_id)
    assert link is not None and link.is_active is False


async def test_blocked_clone_keeps_link_live_for_published_original(
    session, session_factory
) -> None:
    """A resend clone shares the campaign link with the delivered original:
    blocking the clone at delivery must not deactivate a live link."""
    from app.services.content import (
        process_pending_publications,
        request_publication,
        resend_publication,
    )

    channel = PublishingChannel(code="telegram_dlv_clone", chat_id="@dlvc")
    item = ContentItem(title="Clone", body_text=CLEAN_TEXT)
    session.add_all([channel, item])
    await session.commit()
    original = await request_publication(
        session, item.id, None, channel.id, "auto", None, cta_text="Пишите нам"
    )
    await process_pending_publications(_FakeBot("t"), session_factory)
    await session.refresh(original)
    assert original.status == "published"

    clone = await resend_publication(session, original.id, None)
    assert clone.approved_text_hash == original.approved_text_hash
    item.body_text = "Правка после доставки. " + CLEAN_TEXT
    await session.commit()

    outcome = await process_pending_publications(_FakeBot("t"), session_factory)
    assert outcome == {"delivered": 0, "failed": 0}
    await session.refresh(clone)
    assert clone.status == "blocked"
    link = await session.get(ShareLink, clone.cta_share_link_id)
    assert link is not None and link.is_active is True


async def test_delivery_blocks_edited_translation(session, session_factory) -> None:
    """The delivery check also covers publications that deliver a
    translation."""
    from app.services.content import process_pending_publications, request_publication

    channel = PublishingChannel(code="telegram_dlv_tr", chat_id="@dlvt")
    item = ContentItem(title="TR", body_text=CLEAN_TEXT)
    translation = ContentTranslation(
        content_item_id=None, language="en", title="TR EN", body_text=CLEAN_TEXT
    )
    session.add_all([channel, item])
    await session.commit()
    translation.content_item_id = item.id
    session.add(translation)
    await session.commit()
    publication = await request_publication(
        session, item.id, translation.id, channel.id, "auto", None
    )
    assert publication.status == "approved"

    translation.body_text = "Edited after approval. " + CLEAN_TEXT
    await session.commit()
    _FakeBot.sent = []
    outcome = await process_pending_publications(_FakeBot("t"), session_factory)
    assert outcome == {"delivered": 0, "failed": 0}
    assert _FakeBot.sent == []
    await session.refresh(publication)
    assert publication.status == "blocked"


async def test_legacy_row_without_snapshot_resends_when_clean(
    client: httpx.AsyncClient, session
) -> None:
    """Rows approved before D-048 re-queue (resend) through the hard gates
    and the clone carries the snapshot of the gate-checked text."""
    from app.services.content import resend_publication

    owner = await make_user(client, "owner-legacy@example.com", role_codes=["owner"])
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "telegram_legacy", "chat_id": "@legacy"},
        headers=bearer(owner["token"]),
    )
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Legacy", "body_text": CLEAN_TEXT},
        headers=bearer(owner["token"]),
    )
    pub = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item.json()["id"],
              "channel_id": channel.json()["id"], "mode": "auto"},
        headers=bearer(owner["token"]),
    )
    pub_id = pub.json()["id"]
    row = await session.get(ContentPublication, pub_id)
    row.approved_text_hash = None
    row.status = "published"
    await session.commit()

    clone = await resend_publication(session, pub_id, None)
    assert clone is not None and clone.approved_text_hash
    assert clone.status == "approved"


async def test_hash_covers_title_body_and_cta() -> None:
    from app.services.content import approved_text_hash

    base = approved_text_hash("T", "B", None)
    differs = {
        "title": approved_text_hash("T2", "B", None),
        "body": approved_text_hash("T", "B2", None),
        "cta": approved_text_hash("T", "B", "Пишите нам"),
    }
    assert all(value != base for value in differs.values())
    assert approved_text_hash("T", "B", None) == base  # deterministic
