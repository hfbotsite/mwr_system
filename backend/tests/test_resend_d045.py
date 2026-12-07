"""D-045 resend tests: a delivered (published) post can be resent to its
channel without changes — a NEW append-only publication row (approved)
with the same item/translation/channel/CTA; the CURRENT text must match
the approved-text snapshot — an edit after delivery → 422 (D-048); the
delivery loop delivers the clone; errors for non-published sources."""

import httpx
from sqlalchemy import select, text

from app.core.config import get_settings
from app.models.content import ContentPublication
from app.models.identity import User, UserRole
from app.models.marketing import ShareLink, TouchEvent

from conftest import PROTECTED, bearer, make_user
from tests.test_content_pipeline import (
    CLEAN_TEXT,
    FakeMessage,
    make_channel,
    make_item,
)


async def test_resend_creates_approved_clone_and_delivers(
    session, session_factory
) -> None:
    from app.services.content import (
        process_pending_publications,
        resend_publication,
        request_publication,
    )
    from app.services.content import set_publication_status

    creator = User(email="rs-author@example.com", locale="ru", status="active")
    session.add(creator)
    await session.commit()
    await session.refresh(creator)
    channel = await make_channel(session, code="telegram_rs", chat_id="@rs")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/rs")

    publication = await request_publication(
        session, item.id, None, channel.id, "auto", creator.id
    )
    class FirstBot:
        async def send_message(self, chat_id, text, entities=None, **kwargs):
            return FakeMessage()

    await process_pending_publications(FirstBot(), session_factory)
    await session.refresh(publication)
    assert publication.status == "published"

    # resend by the same creator
    clone = await resend_publication(session, publication.id, creator.id)
    assert clone is not None
    assert clone.id != publication.id
    assert clone.status == "approved"
    assert clone.content_item_id == item.id
    assert clone.channel_id == channel.id
    assert clone.mode == publication.mode
    assert clone.created_by == creator.id
    # original stays published (append-only audit trail)
    await session.refresh(publication)
    assert publication.status == "published"

    # the delivery loop delivers the clone
    class SecondBot:
        async def send_message(self, chat_id, text, entities=None, **kwargs):
            return FakeMessage()

    outcome = await process_pending_publications(SecondBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    await session.refresh(clone)
    assert clone.status == "published"


async def test_resend_carries_cta_link(session, session_factory) -> None:
    """The clone keeps the original CTA text and campaign link; delivery
    appends the CTA line as usual."""
    from app.services.content import (
        process_pending_publications,
        request_publication,
        resend_publication,
        set_publication_status,
    )

    owner = User(email="rs-cta@example.com", locale="ru", status="active")
    session.add(owner)
    await session.flush()
    role_id = (
        await session.execute(text("SELECT id FROM roles WHERE code = 'owner'"))
    ).scalar_one()
    session.add(UserRole(user_id=owner.id, role_id=role_id))
    await session.commit()
    await session.refresh(owner)
    channel = await make_channel(session, code="telegram_rs2", chat_id="@rs2")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/rs2")
    publication = await request_publication(
        session, item.id, None, channel.id, "manual_review", owner.id,
        cta_text="Пишите нам",
    )
    await set_publication_status(session, publication.id, "approved", None)
    await process_pending_publications(_OkBot(), session_factory)
    await session.refresh(publication)
    assert publication.status == "published"

    clone = await resend_publication(session, publication.id, owner.id)
    assert clone.cta_text == publication.cta_text
    assert clone.cta_share_link_id == publication.cta_share_link_id

    class CtaBot:
        async def send_message(self, chat_id, text, entities=None, **kwargs):
            captured.append(text)
            return FakeMessage()

    captured: list[str] = []
    outcome = await process_pending_publications(CtaBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    assert (
        f"Пишите нам: https://t.me/{get_settings().bot_username}?start="
        in captured[0]
    )


class _OkBot:
    async def send_message(self, chat_id, text, entities=None, **kwargs):
        return FakeMessage()


async def test_resend_errors_and_permissions(
    client: httpx.AsyncClient, session
) -> None:
    """Only delivered posts can be resent (422 for central-less states);
    partner without content:publish → 403; unknown id → 404; a cloned row
    is NOT resendable again until delivered (it is approved, not
    published)."""
    from app.services.content import (
        request_publication,
        resend_publication,
    )

    owner = await make_user(client, "owner-rs3@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-rs3@example.com", role_codes=["partner"])
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "tg_rs3", "chat_id": "@rs3", "language": "ru"},
        headers=bearer(owner["token"]),
    )
    channel_id = channel.json()["id"]
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "RS3", "body_text": CLEAN_TEXT, "language": "ru"},
        headers=bearer(owner["token"]),
    )
    item_id = item.json()["id"]
    publication = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "channel_id": channel_id,
              "mode": "auto"},
        headers=bearer(owner["token"]),
    )
    assert publication.status_code == 201
    pub_id = publication.json()["id"]
    assert publication.json()["status"] == "approved"  # not delivered yet

    # resend before delivery → 422
    too_early = await client.post(
        f"/api/v1/content/publications/{pub_id}/resend",
        headers=bearer(owner["token"]),
    )
    assert too_early.status_code == 422
    assert "published" in too_early.json()["detail"]

    # unknown id → 404
    missing = await client.post(
        "/api/v1/content/publications/999999/resend",
        headers=bearer(owner["token"]),
    )
    assert missing.status_code == 404

    # partner without content:publish → 403
    denied = await client.post(
        f"/api/v1/content/publications/{pub_id}/resend",
        headers=bearer(partner["token"]),
    )
    assert denied.status_code == 403

    # review P1-2: the TRANSLATION edited to income-claims material after
    # delivery (translations freeze only while pending/approved) → resend
    # re-runs the gates on the CURRENT text and refuses with 422.
    tr = await client.post(
        f"/api/v1/content/items/{item_id}/translations",
        json={"language": "en", "title": "RS3 EN", "body_text": CLEAN_TEXT},
        headers=bearer(owner["token"]),
    )
    assert tr.status_code == 201, tr.text
    tr_pub = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "translation_id": tr.json()["id"],
              "channel_id": channel_id, "mode": "auto"},
        headers=bearer(owner["token"]),
    )
    assert tr_pub.status_code == 201
    tr_id = tr_pub.json()["id"]
    from app.models.content import ContentPublication as _CP

    row = await session.get(_CP, tr_id)
    row.status = "published"
    await session.commit()

    bad_tr = await client.post(
        f"/api/v1/content/items/{item_id}/translations",
        json={"language": "en", "title": "RS3 EN bad",
              "body_text": "Гарантированный доход без усилий. независимый дистрибьютор"},
        headers=bearer(owner["token"]),
    )
    assert bad_tr.status_code == 201
    refused = await client.post(
        f"/api/v1/content/publications/{tr_id}/resend",
        headers=bearer(owner["token"]),
    )
    assert refused.status_code == 422
    assert "changed after approval" in refused.json()["detail"]
