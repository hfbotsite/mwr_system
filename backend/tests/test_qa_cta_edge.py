"""QA gate edge-case tests for publication CTA deep links (D-035 Этап C).

Written by the independent QA gate; not part of the product test suite.
Covers: whitespace-only cta_text, empty cta_text, deactivated link,
a second delivery with CTA, gates with cta_text, caption truncation,
approval flow with CTA, blocked publication link creation.
"""

from sqlalchemy import select

from app.models.content import ContentPublication, MediaAsset
from app.models.marketing import ShareLink
from app.services.content import (
    process_pending_publications,
    request_publication,
    set_publication_status,
)
from app.core.config import get_settings

from tests.test_content_pipeline import CLEAN_TEXT, FakeMessage, make_channel, make_item


def _cta_tail(code: str) -> str:
    return (
        f"https://t.me/{get_settings().bot_username}?start={code}"
    )


async def _link_for(session, publication):
    return (
        await session.execute(
            select(ShareLink).where(ShareLink.id == publication.cta_share_link_id)
        )
    ).scalar_one()


async def test_qa_whitespace_only_cta(session, session_factory):
    """cta_text = '   ' (whitespace only): is a link created? is the line
    appended?"""
    channel = await make_channel(session, code="qa_ws_ch", chat_id="@qa_ws")
    item = await make_item(session, external_url="https://example.com/qa-ws")
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None, cta_text="   "
    )
    links = (
        await session.execute(
            select(ShareLink).where(ShareLink.campaign == f"content-{item.id}")
        )
    ).scalars().all()
    captured: list[str] = []

    class Bot:
        async def send_message(self, chat_id, text, entities=None, **kwargs):
            captured.append(text)
            return FakeMessage()

    await process_pending_publications(Bot(), session_factory)
    # Report what actually happens:
    print(f"QA-WS: links={len(links)} appended={captured[0].endswith(': ' + _cta_tail(links[0].code)) if links else None!r} text={captured[0][-60:]!r}")
    assert publication.status == "approved"
    # Fixed behavior (QA D3): whitespace-only cta_text is stripped to None
    # by the service — no link, no CTA line, delivered text is the body only.
    assert publication.cta_text is None
    assert publication.cta_share_link_id is None
    assert len(links) == 0, "whitespace-only cta_text must NOT create a link"
    expected_text = item.title + "\n\n" + item.body_text
    assert captured[0] == expected_text


async def test_qa_empty_string_cta(session, session_factory):
    """cta_text = '' must not create a link."""
    channel = await make_channel(session, code="qa_empty_ch", chat_id="@qa_empty")
    item = await make_item(session, external_url="https://example.com/qa-empty")
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None, cta_text=""
    )
    links = (
        await session.execute(
            select(ShareLink).where(ShareLink.campaign == f"content-{item.id}")
        )
    ).scalars().all()
    assert publication.cta_share_link_id is None
    assert links == []


async def test_qa_deactivated_link_not_appended(session, session_factory):
    """(d) is_active=False on the CTA link → delivery must NOT append."""
    channel = await make_channel(session, code="qa_off_ch", chat_id="@qa_off")
    item = await make_item(session, external_url="https://example.com/qa-off")
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None, cta_text="Подробности в боте"
    )
    link = await _link_for(session, publication)
    link.is_active = False
    await session.commit()

    captured: list[str] = []

    class Bot:
        async def send_message(self, chat_id, text, entities=None, **kwargs):
            captured.append(text)
            return FakeMessage()

    outcome = await process_pending_publications(Bot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    expected_tail = f"Подробности в боте: {_cta_tail(link.code)}"
    assert not captured[0].endswith(expected_tail), (
        "deactivated link: CTA line must not be appended"
    )
    assert captured[0] == f"{item.title}\n\n{item.body_text}"


async def test_qa_second_delivery_with_cta(session, session_factory):
    """A CTA publication that failed once, delivered again (D-050: the
    owner deletes the post and creates it anew — here the row is put back
    to approved directly): no double append, no link dup."""
    channel = await make_channel(session, code="qa_retry_ch", chat_id="@qa_retry")
    item = await make_item(session, external_url="https://example.com/qa-retry")
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None, cta_text="Начать"
    )
    link = await _link_for(session, publication)

    class BadBot:
        async def send_message(self, chat_id, text, entities=None, **kwargs):
            raise RuntimeError("telegram down")

    class GoodBot:
        async def send_message(self, chat_id, text, entities=None, **kwargs):
            GoodBot.texts.append(text)
            return FakeMessage()
    GoodBot.texts = []

    outcome = await process_pending_publications(BadBot(), session_factory)
    assert outcome == {"delivered": 0, "failed": 1}
    # the delivery loop committed 'failed' in another session — use a fresh one
    from tests.test_content_pipeline import reapprove

    await reapprove(session_factory, publication.id)
    outcome2 = await process_pending_publications(GoodBot(), session_factory)
    assert outcome2 == {"delivered": 1, "failed": 0}
    links = (
        await session.execute(
            select(ShareLink).where(ShareLink.campaign == f"content-{item.id}")
        )
    ).scalars().all()
    assert len(links) == 1, "a second delivery must not duplicate the campaign link"
    assert len(GoodBot.texts) == 1
    expected_tail = f"Начать: {_cta_tail(link.code)}"
    assert GoodBot.texts[0].endswith(expected_tail)
    assert GoodBot.texts[0].count("Начать: ") == 1, "no double append on the second delivery"


async def test_qa_gates_still_apply_with_cta(session):
    """(g) income-claims material with cta_text stays blocked (auto)."""
    channel = await make_channel(session, code="qa_gate_ch", chat_id="@qa_gate")
    bad_body = "Гарантированный доход с каждой поездки. независимый дистрибьютор"
    item = await make_item(
        session, title="Доход с отдыха", body=bad_body,
        external_url="https://example.com/qa-gate",
    )
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None,
        cta_text="Подробности в боте",
    )
    assert publication.status == "blocked"
    assert "income claims" in (publication.blocked_reason or "")
    # Factual check: the link is still created for a blocked publication.
    links = (
        await session.execute(
            select(ShareLink).where(ShareLink.campaign == f"content-{item.id}")
        )
    ).scalars().all()
    # Fixed behavior (QA D4): a blocked publication is terminal and never
    # delivers, so no campaign link is created for it.
    assert publication.cta_share_link_id is None
    assert len(links) == 0


async def test_qa_attribution_gate_with_cta(session):
    """(g) attribution-missing material with cta_text stays blocked."""
    channel = await make_channel(session, code="qa_attr_ch", chat_id="@qa_attr")
    item = await make_item(
        session, body="Отдых и направления, без приписки.",
        external_url="https://example.com/qa-attr",
    )
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None,
        cta_text="Начать",
    )
    assert publication.status == "blocked"
    assert "attribution" in (publication.blocked_reason or "")


async def test_qa_cta_returns_counted_from_touch_events(session, session_factory):
    """(g/i) conditional mode with CTA: approval flow unaffected and
    delivery appends CTA after approval."""
    channel = await make_channel(session, code="qa_appr_ch", chat_id="@qa_appr")
    item = await make_item(session, external_url="https://example.com/qa-appr")
    publication = await request_publication(
        session, item.id, None, channel.id, "conditional", None,
        cta_text="Подробности в боте",
    )
    assert publication.status == "pending"
    approved = await set_publication_status(session, publication.id, "approved")
    assert approved is not None and approved.status == "approved"

    captured: list[str] = []

    class Bot:
        async def send_message(self, chat_id, text, entities=None, **kwargs):
            captured.append(text)
            return FakeMessage()

    outcome = await process_pending_publications(Bot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    link = await _link_for(session, publication)
    assert captured[0].endswith(f"Подробности в боте: {_cta_tail(link.code)}")


async def test_qa_caption_truncation_with_long_body(session, session_factory, monkeypatch, tmp_path):
    """Photo path: is the CTA line still intact after caption truncation?"""
    from app.services.media_storage import save_media_file

    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    channel = await make_channel(session, code="qa_cap_ch", chat_id="@qa_cap")
    long_body = "независимый дистрибьютор. " + (
        "Очень длинный текст про направления и отели. " * 60
    ).strip()
    item = await make_item(
        session, body=long_body, external_url="https://example.com/qa-cap"
    )
    key = save_media_file(item.id, "post.jpg", b"fake-jpeg-bytes")
    session.add(
        MediaAsset(content_item_id=item.id, file_key=key, rights_status="confirmed")
    )
    await session.commit()
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None,
        cta_text="Подробности в боте",
    )
    # Fixed behavior (QA D2): the caption-window gate blocks the request in
    # EVERY mode — a body without room for the CTA + attribution inside the
    # 1024-char window must never go out (no cut-off URL, no lost marker).
    assert publication.status == "blocked"
    assert "cta beyond photo caption limit" in (publication.blocked_reason or "")
    assert publication.cta_share_link_id is None


async def test_qa_cta_text_itself_not_gate_scanned(session):
    """(i) Does the income-claims gate scan the cta_text itself?"""
    channel = await make_channel(session, code="qa_ctagate_ch", chat_id="@qa_ctagate")
    item = await make_item(session, external_url="https://example.com/qa-ctagate")
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None,
        cta_text="Гарантированный доход — жми здесь",
    )
    print(f"QA-CTAGATE: status={publication.status} blocked_reason={publication.blocked_reason!r}")
    links = (
        await session.execute(
            select(ShareLink).where(ShareLink.campaign == f"content-{item.id}")
        )
    ).scalars().all()
    print(f"QA-CTAGATE: links={len(links)} is_active={[l.is_active for l in links]}")
    # Fixed behavior (QA D1): the income-claims gate scans cta_text too.
    assert publication.status == "blocked"
    assert "income claims detected in CTA" in (publication.blocked_reason or "")
    assert len(links) == 0
