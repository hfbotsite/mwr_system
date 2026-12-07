"""D-044 tests: personal MWR Life referral URL — PATCH management, [[MWR]]
token expansion in the delivered text, clickable attribution tail entity,
item-detail exposure for the preview."""

from pathlib import Path

import httpx
from sqlalchemy import select

from app.models.content import ContentPublication
from app.models.identity import User
from app.services.content import apply_mwr_token, mwr_entities

from conftest import PROTECTED, bearer, make_user
from tests.test_content_pipeline import CLEAN_TEXT, make_channel, make_item, FakeMessage

ATTR = "Материал подготовлен независимым дистрибьютором MWR Life."


def test_token_expansion_and_tail_entity() -> None:
    """[[MWR]] → the referral URL (autolink); the LAST «MWR Life» gets a
    UTF-16 (offset, length) for the text_link entity; without a URL the
    token degrades to the plain mention."""
    body = "Текст с [[MWR]] внутри. " + ATTR
    expanded = apply_mwr_token(body, "https://mwrlifekz.com/Wanderlog")
    assert "[[MWR]]" not in expanded
    # D-044 amendment: the token expands to the WORDS «MWR Life» — the
    # link is hidden behind them via entities, the raw URL never appears.
    assert "https://mwrlifekz.com/Wanderlog" not in expanded
    spans = mwr_entities(expanded)
    assert len(spans) == 2  # token mention + attribution tail
    for off, length in spans:
        assert expanded[off: off + length] == "MWR Life"

    no_url = apply_mwr_token(body, None)
    assert "[[MWR]]" not in no_url and "MWR Life" in no_url


async def test_delivery_attaches_tail_entity(
    session, session_factory
) -> None:
    """Delivery passes a text_link entity for the attribution «MWR Life»
    with the creator's referral URL; the token is expanded in the text."""
    from app.services.content import (
        process_pending_publications,
        request_publication,
    )

    creator = User(
        email="mwr-author@example.com", locale="ru", status="active",
        mwr_ref_url="https://mwrlifekz.com/Wanderlog",
    )
    session.add(creator)
    await session.commit()
    await session.refresh(creator)

    channel = await make_channel(session, code="telegram_mwr", chat_id="@mwr")
    body = "Пост с [[MWR]] в тексте. " + ATTR
    item = await make_item(session, body=body, external_url="https://example.com/mwr")
    # created_by is set directly (make_item has no creator param)
    item.created_by = creator.id
    await session.commit()

    publication = await request_publication(
        session, item.id, None, channel.id, "auto", creator.id
    )

    captured: dict = {}

    class Bot:
        async def send_message(self, chat_id, text, entities=None, **kwargs):
            captured["text"] = text
            captured["entities"] = entities
            return FakeMessage()

        async def send_photo(self, chat_id, photo, caption=None, **kwargs):
            raise AssertionError("text post must use send_message")

    outcome = await process_pending_publications(Bot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    text = captured["text"]
    assert "[[MWR]]" not in text
    assert "https://mwrlifekz.com/Wanderlog" not in text  # hidden behind words
    entities = captured["entities"]
    # every «MWR Life» mention (the [[MWR]] token + the attribution tail)
    # carries the hidden referral link
    assert entities is not None and len(entities) == 2
    for e in entities:
        assert e.url == "https://mwrlifekz.com/Wanderlog"
        assert text[e.offset: e.offset + e.length] == "MWR Life"
        assert e.type == "text_link"


async def test_delivery_without_ref_url_stays_plain(
    session, session_factory
) -> None:
    """No personal URL → no entities at all; the token degrades to the
    plain mention (never a raw [[MWR]])."""
    from app.services.content import (
        process_pending_publications,
        request_publication,
    )

    creator = User(email="mwr-plain@example.com", locale="ru", status="active")
    session.add(creator)
    await session.commit()
    await session.refresh(creator)
    channel = await make_channel(session, code="telegram_mwr2", chat_id="@mwr2")
    item = await make_item(
        session, body="Пост [[MWR]]. " + CLEAN_TEXT,
        external_url="https://example.com/mwr2",
    )
    item.created_by = creator.id
    await session.commit()
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", creator.id
    )

    captured: dict = {}

    class Bot:
        async def send_message(self, chat_id, text, entities=None, **kwargs):
            captured["text"] = text
            captured["entities"] = entities
            return FakeMessage()

    outcome = await process_pending_publications(Bot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    assert "[[MWR]]" not in captured["text"]
    assert captured["entities"] is None


async def test_mwr_ref_url_endpoint(client: httpx.AsyncClient) -> None:
    """PATCH /users/{id}/mwr-ref-url: set, clear, invalid → 422; the value
    round-trips through GET /users and the item detail exposure."""
    owner = await make_user(client, "owner-ref@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-ref@example.com", role_codes=["partner"])

    ok = await client.patch(
        f"/api/v1/users/{partner['id']}/mwr-ref-url",
        json={"url": "https://mwrlifekz.com/Wanderlog"},
        headers=bearer(owner["token"]),
    )
    assert ok.status_code == 200
    assert ok.json()["mwr_ref_url"] == "https://mwrlifekz.com/Wanderlog"

    # the item creator (owner below) needs the url for the detail exposure
    await client.patch(
        f"/api/v1/users/{owner['id']}/mwr-ref-url",
        json={"url": "https://mwrlifekz.com/Wanderlog"},
        headers=bearer(owner["token"]),
    )

    listed = await client.get("/api/v1/users", headers=bearer(owner["token"]))
    row = next(u for u in listed.json()["items"] if u["id"] == partner["id"])
    assert row["mwr_ref_url"] == "https://mwrlifekz.com/Wanderlog"

    # item detail exposes the creator's url for the preview
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Ref item", "body_text": "Текст [[MWR]]",
              "language": "ru"},
        headers=bearer(owner["token"]),
    )
    # content:manage — owner has it
    detail = await client.get(
        f"/api/v1/content/items/{item.json()['id']}",
        headers=bearer(owner["token"]),
    )
    assert detail.status_code == 200
    assert detail.json()["creator_mwr_ref_url"] == "https://mwrlifekz.com/Wanderlog"

    # invalid URL → 422
    bad = await client.patch(
        f"/api/v1/users/{partner['id']}/mwr-ref-url",
        json={"url": "ftp://nope"},
        headers=bearer(owner["token"]),
    )
    assert bad.status_code == 422

    # clear
    cleared = await client.patch(
        f"/api/v1/users/{partner['id']}/mwr-ref-url",
        json={"url": None},
        headers=bearer(owner["token"]),
    )
    assert cleared.status_code == 200 and cleared.json()["mwr_ref_url"] is None
