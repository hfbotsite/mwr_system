"""D-077 (owner, 15.12.2026): the EN posting flow in the Studio.

* GET /content/publications/{id} - the LIVE status of one row plus the
  other language's pair (the modal decides its buttons by this, not by
  the possibly stale list the page was rendered with);
* POST /deliver?pair=true - one click delivers the approved RU row AND
  its approved EN pair (mirrors the D-060 pair approval);
* a non-approved row still refuses /deliver with 404 (the stale-button
  path the owner reported stays closed server-side).
"""

import socket

import httpx
import pytest

from app.core.config import get_settings
from app.core.db import get_session_factory
from app.main import app
from test_bot_offline_d046 import (
    FAKE_BOT_TOKEN,
    PROTECTED,
    _FakeTelegramBot,
    _item,
    _publish,
    _translation_id,
)


@pytest.fixture
def no_network(monkeypatch) -> list[str]:
    """The DNS tripwire (declared here because an imported fixture cannot
    reach the sibling fixtures of its source module)."""
    attempted = []

    def _blocked(host, *args, **kwargs):
        attempted.append(str(host))
        raise RuntimeError("network access blocked by the test")

    monkeypatch.setattr(socket, "getaddrinfo", _blocked)
    monkeypatch.setattr(socket, "gethostbyname", _blocked)
    return attempted


class _RecordingBot(_FakeTelegramBot):
    """Remembers every instance: the pair delivery builds TWO bots (one
    per deliver_publication_now call), and only the last one is kept in
    the inherited ``last``."""

    instances = []

    def __init__(self, token: str) -> None:
        super().__init__(token)
        _RecordingBot.instances.append(self)


@pytest.fixture
def fake_telegram(monkeypatch, no_network, session_factory):
    """A fake token + a fake Bot class + the test session factory for the
    endpoint's immediate-delivery dependency (a copy of the fixture from
    test_bot_offline_d046 - an imported fixture cannot reach its sibling
    fixtures of the source module)."""
    monkeypatch.setattr(get_settings(), "bot_token", FAKE_BOT_TOKEN)
    monkeypatch.setattr("aiogram.Bot", _RecordingBot)
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    _RecordingBot.last = None
    _RecordingBot.instances = []
    yield _RecordingBot
    app.dependency_overrides.pop(get_session_factory, None)


async def _channel_of_language(client, tag, language):
    res = await client.post(
        "/api/v1/content/channels",
        json={"code": "tg_d077_" + tag, "chat_id": "@qa_d077_" + tag, "language": language},
        headers=PROTECTED,
    )
    assert res.status_code == 201, "channel: HTTP %s: %s" % (res.status_code, res.text)
    return res.json()["id"]


async def _status(client, publication_id):
    res = await client.get(
        "/api/v1/content/publications/%d" % publication_id, headers=PROTECTED
    )
    assert res.status_code == 200, "GET publication: HTTP %s" % res.status_code
    return res.json()["status"]


async def _approve(client, publication_id):
    """Approve the row unless the request gate already approved it
    (a clean text makes the publication born approved, D-048)."""
    if await _status(client, publication_id) == "pending":
        res = await client.post(
            "/api/v1/content/publications/%d/approve" % publication_id,
            headers=PROTECTED,
        )
        assert res.status_code == 200, "approve: HTTP %s: %s" % (res.status_code, res.text)


async def _approved_pair(client, tag):
    """(item_id, ru publication id, en publication id) - the RU row with
    the item text and the EN row with the EN translation, both approved."""
    ru_channel = await _channel_of_language(client, tag + "_ru", "ru")
    en_channel = await _channel_of_language(client, tag + "_en", "en")
    item_id = await _item(client, tag)
    translation_id = await _translation_id(client, item_id, tag)
    ru_pub = await _publish(client, item_id, ru_channel)
    assert ru_pub.status_code == 201, ru_pub.text
    en_pub = await _publish(client, item_id, en_channel, translation_id=translation_id)
    assert en_pub.status_code == 201, en_pub.text
    ru_id = ru_pub.json()["id"]
    en_id = en_pub.json()["id"]
    await _approve(client, ru_id)
    await _approve(client, en_id)
    assert await _status(client, ru_id) == "approved"
    assert await _status(client, en_id) == "approved"
    return item_id, ru_id, en_id


async def test_get_publication_reports_live_status_and_pair(client, session):
    _, ru_id, en_id = await _approved_pair(client, "getpair")
    ru = (await client.get("/api/v1/content/publications/%d" % ru_id, headers=PROTECTED)).json()
    assert ru["status"] == "approved"
    assert ru["pair_id"] == en_id
    assert ru["pair_status"] == "approved"
    en = (await client.get("/api/v1/content/publications/%d" % en_id, headers=PROTECTED)).json()
    assert en["pair_id"] == ru_id and en["pair_status"] == "approved"


async def test_deliver_pair_sends_both_and_publishes_both(client, session, fake_telegram):
    _, ru_id, en_id = await _approved_pair(client, "dlpair")
    res = await client.post(
        "/api/v1/content/publications/%d/deliver?pair=true" % ru_id, headers=PROTECTED
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "published", body
    assert body["pair"] and body["pair"]["id"] == en_id, body
    assert body["pair"]["status"] == "published", body
    assert await _status(client, ru_id) == "published"
    assert await _status(client, en_id) == "published"
    assert len(_RecordingBot.instances) == 2  # one bot per delivered row
    total_sends = sum(len(b.sent) for b in _RecordingBot.instances)
    assert total_sends == 2, [b.sent for b in _RecordingBot.instances]


async def test_deliver_without_pair_touches_only_this_row(client, session, fake_telegram):
    _, ru_id, en_id = await _approved_pair(client, "dlone")
    res = await client.post(
        "/api/v1/content/publications/%d/deliver" % ru_id, headers=PROTECTED
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "published"
    assert body["pair"] is None, body
    assert await _status(client, ru_id) == "published"
    assert await _status(client, en_id) == "approved"


async def test_deliver_pair_ignores_a_pair_that_is_not_approved(client, session, fake_telegram):
    _, ru_id, en_id = await _approved_pair(client, "dlpairskip")
    res = await client.post(
        "/api/v1/content/publications/%d/deliver" % en_id, headers=PROTECTED
    )
    assert res.status_code == 200 and res.json()["status"] == "published"
    res = await client.post(
        "/api/v1/content/publications/%d/deliver?pair=true" % ru_id, headers=PROTECTED
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "published"
    assert body["pair"] is None, body


async def test_deliver_refuses_a_row_that_is_not_approved(client, session, fake_telegram):
    _, ru_id, _ = await _approved_pair(client, "dl404")
    res = await client.post(
        "/api/v1/content/publications/%d/deliver" % ru_id, headers=PROTECTED
    )
    assert res.status_code == 200 and res.json()["status"] == "published"
    res = await client.post(
        "/api/v1/content/publications/%d/deliver" % ru_id, headers=PROTECTED
    )
    assert res.status_code == 404, res.text


async def test_unknown_publication_is_404(client, session):
    res = await client.get("/api/v1/content/publications/999999", headers=PROTECTED)
    assert res.status_code == 404
