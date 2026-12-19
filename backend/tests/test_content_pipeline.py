"""Content Intelligence pipeline tests (MVP-008, service level).

Ingestion uses an injectable fake fetcher; delivery uses a fake bot.
Compliance gates: income claims / attribution / media rights."""

import pytest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from sqlalchemy import select  # noqa: E402  (moved up for readability)

from app.models.audience import AiResult
from app.models.content import (
    ContentItem,
    ContentPublication,
    ContentSource,
    MediaAsset,
    PublishingChannel,
)
from app.services.content import (
    classify_content,
    ingest_source,
    process_pending_publications,
    request_publication,
    run_gates,
    set_publication_status,
    upsert_translation,
)

CLEAN_TEXT = (
    "Красивые направления и отели к отпуску. "
    "Материал подготовлен независимым дистрибьютором."
)
ATTRIBUTION_NOTE = "независимый дистрибьютор"


async def make_source(session, code="rss-main", url="https://example.com/feed"):
    source = ContentSource(code=code, name="Main feed", kind="rss", url=url, language="ru")
    session.add(source)
    await session.commit()
    await session.refresh(source)
    return source


async def make_channel(session, code="telegram_ru", chat_id="@tgi_ru", active=True):
    channel = PublishingChannel(code=code, chat_id=chat_id, is_active=active)
    session.add(channel)
    await session.commit()
    await session.refresh(channel)
    return channel


async def make_item(session, title="Обзор направления", body=CLEAN_TEXT, **kwargs):
    item = ContentItem(title=title, body_text=body, language="ru", **kwargs)
    session.add(item)
    await session.commit()
    await session.refresh(item)
    return item


async def reapprove(session_factory, publication_id):
    """D-050 removed «Повторить»: a failed post is deleted and created
    anew by the owner. Tests of the DELIVERY itself put the row back to
    approved directly."""
    async with session_factory() as fresh:
        row = await fresh.get(ContentPublication, publication_id)
        row.status = "approved"
        row.blocked_reason = None
        await fresh.commit()


class FakeMessage:
    message_id = 777


async def test_ingestion_dedupes_and_creates(session) -> None:
    source = await make_source(session)
    existing = ContentItem(
        source_id=source.id, external_url="https://example.com/old",
        title="Old", body_text="x", language="ru",
    )
    session.add(existing)
    await session.commit()

    async def fake_fetcher(url: str):
        return [
            {"title": "Новый пост", "url": "https://example.com/new-1", "body": "текст"},
            {"title": "Ещё пост", "url": "https://example.com/new-2", "body": "текст"},
            {"title": "Дубль", "url": "https://example.com/old", "body": "текст"},
        ]

    outcome = await ingest_source(session, source, fake_fetcher)
    assert outcome == {"created": 2, "skipped": 1}
    items = (await session.execute(select(ContentItem))).scalars().all()
    assert len(items) == 3  # pre-existing + 2 new
    assert all(i.status == "discovered" for i in items)


async def test_classification_logs_and_maps_audience(session) -> None:
    item = await make_item(session, title="Лучшие отели и курорты сезона")
    topic, audience = classify_content(session, item)
    # D-078: the three channel categories are checked first — hotel
    # texts map to "destinations" (the hotels bucket is merged there).
    assert topic == "destinations" and audience == "customer"
    log = (
        await session.execute(select(AiResult).where(AiResult.task_type == "content_classification"))
    ).scalar_one()
    assert log.model == "content-classifier-v1"
    assert '"topic": "destinations"' in log.output_json


async def test_classification_neutral_text_gives_none(session) -> None:
    item = await make_item(session, title="Проверка", body="Спокойный текст без темы")
    topic, audience = classify_content(session, item)
    assert topic is None and audience is None


async def test_gates_income_claims_block(session) -> None:
    item = await make_item(
        session,
        title="Гарантированный доход с отдыха",
        body=f"Отдыхай и зарабатывай. {ATTRIBUTION_NOTE}",
    )
    reasons = await run_gates(session, item, item.body_text)
    assert any("income claims" in r for r in reasons)


async def test_gates_attribution_required(session) -> None:
    item = await make_item(session, title="Чистый текст", body="Про направления, без приписки.")
    reasons = await run_gates(session, item, item.body_text)
    assert any("attribution missing" in r for r in reasons)


async def test_gates_media_rights_block_auto(session) -> None:
    item = await make_item(session, body=f"{CLEAN_TEXT}")
    from app.models.content import MediaAsset

    session.add(
        MediaAsset(content_item_id=item.id, file_key="s3://media/1.jpg",
                   rights_status="unknown")
    )
    await session.commit()
    reasons = await run_gates(session, item, CLEAN_TEXT)
    assert any("media rights" in r for r in reasons)


async def test_gates_clean_text_passes(session) -> None:
    item = await make_item(session)
    assert await run_gates(session, item, item.body_text) == []


async def test_publication_modes_and_gates(session) -> None:
    channel = await make_channel(session)
    clean = await make_item(session)
    claims = await make_item(
        session, title="Доход", body=f"Гарантированный доход. {ATTRIBUTION_NOTE}",
        external_url="https://example.com/claims",
    )
    approved = await request_publication(session, clean.id, None, channel.id, "auto", None)
    assert approved.status == "approved"
    conditional = await request_publication(
        session, clean.id, None, channel.id, "conditional", None
    )
    assert conditional.status == "pending"
    manual = await request_publication(
        session, claims.id, None, channel.id, "manual_review", None
    )
    assert manual.status == "pending"
    blocked = await request_publication(
        session, claims.id, None, channel.id, "auto", None
    )
    assert blocked.status == "blocked"
    assert "income claims" in blocked.blocked_reason


async def test_publication_media_rights_block_auto(session) -> None:
    from app.models.content import MediaAsset

    channel = await make_channel(session, code="telegram_en", chat_id="@tgi_en")
    item = await make_item(session, title="С медиа", body=CLEAN_TEXT,
                           external_url="https://example.com/media")
    session.add(
        MediaAsset(content_item_id=item.id, file_key="s3://media/x.jpg",
                   rights_status="unknown")
    )
    await session.commit()
    blocked = await request_publication(session, item.id, None, channel.id, "auto", None)
    assert blocked.status == "blocked"
    conditional = await request_publication(
        session, item.id, None, channel.id, "conditional", None
    )
    assert conditional.status == "pending"


async def test_publication_validations(session) -> None:
    channel = await make_channel(session, code="telegram_rr", chat_id="@x")
    item = await make_item(session)
    with pytest.raises(ValueError):
        await request_publication(session, item.id, None, channel.id, "instant", None)
    with pytest.raises(ValueError):
        await request_publication(session, 999999, None, channel.id, "auto", None)
    translation = await upsert_translation(
        session, item.id, "en", "EN title", CLEAN_TEXT, None
    )
    ok = await request_publication(
        session, item.id, translation.id, channel.id, "auto", None
    )
    assert ok.status == "approved"
    other = await make_item(session, title="Другой", body="x",
                            external_url="https://example.com/other")
    with pytest.raises(ValueError):
        await request_publication(
            session, other.id, translation.id, channel.id, "auto", None
        )


async def test_set_publication_status_approve_reject(session) -> None:
    channel = await make_channel(session, code="telegram_st", chat_id="@st")
    item = await make_item(session, external_url="https://example.com/st")
    publication = await request_publication(
        session, item.id, None, channel.id, "manual_review", None
    )
    approved = await set_publication_status(session, publication.id, "approved", None)
    assert approved.status == "approved"
    assert await set_publication_status(session, publication.id, "approved", None) is None
    rejected = await request_publication(
        session, item.id, None, channel.id, "manual_review", None
    )
    assert (await set_publication_status(session, rejected.id, "rejected", None)).status == "rejected"
    # Invalid transition name on a PENDING publication → ValueError;
    # a non-pending publication simply returns None (idempotent guard).
    pending2 = await request_publication(
        session, item.id, None, channel.id, "manual_review", None
    )
    with pytest.raises(ValueError):
        await set_publication_status(session, pending2.id, "published", None)
    assert await set_publication_status(session, publication.id, "published", None) is None


async def test_delivery_loop_publishes_and_fails(session, session_factory) -> None:
    channel = await make_channel(session, code="telegram_dl", chat_id="@deliver")
    item = await make_item(session, body=CLEAN_TEXT, external_url="https://example.com/dl")
    publication = await request_publication(session, item.id, None, channel.id, "auto", None)

    class GoodBot:
        async def send_message(self, chat_id, text, **kwargs):
            assert chat_id == "@deliver"
            return FakeMessage()

        async def send_photo(self, chat_id, photo, caption=None, **kwargs):
            assert chat_id == "@deliver"
            return FakeMessage()

    class BadBot:
        async def send_message(self, chat_id, text, **kwargs):
            raise RuntimeError("telegram down")

    outcome = await process_pending_publications(GoodBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    # Column-select: the delivery was committed by ANOTHER session, so the
    # fixture session's identity map is stale — a column projection bypasses
    # ORM instance refresh (async attribute access outside greenlet fails).
    row = (
        await session.execute(
            select(
                ContentPublication.status,
                ContentPublication.published_message_id,
            ).where(ContentPublication.id == publication.id)
        )
    ).first()
    assert row.status == "published"
    assert row.published_message_id == "777"

    pending2 = await request_publication(
        session, item.id, None, channel.id, "manual_review", None
    )
    await set_publication_status(session, pending2.id, "approved", None)
    outcome = await process_pending_publications(BadBot(), session_factory)
    assert outcome["failed"] == 1
    failed_row = (
        await session.execute(
            select(ContentPublication.blocked_reason).where(
                ContentPublication.status == "failed"
            )
        )
    ).first()
    assert failed_row is not None
    assert "telegram down" in failed_row.blocked_reason


async def test_translation_upsert_same_id(session) -> None:
    item = await make_item(session)
    first = await upsert_translation(session, item.id, "en", "T1", "B1", None)
    second = await upsert_translation(session, item.id, "en", "T2", "B2", None)
    assert first.id == second.id
    assert second.title == "T2"


async def test_delivery_sends_photo_with_caption(
    session, session_factory, monkeypatch, tmp_path
) -> None:
    """Confirmed-rights photo → send_photo with the text as caption.

    No aiogram import here (host test env is aiogram-free): the fake bot
    asserts on ``photo.path`` — aiogram's FSInputFile exposes the file path
    under that attribute, which is what reaches Telegram."""
    from app.services.media_storage import save_media_file

    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    channel = await make_channel(session, code="telegram_ph", chat_id="@photo")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/ph")
    key = save_media_file(item.id, "post.jpg", b"fake-jpeg-bytes")
    session.add(
        MediaAsset(content_item_id=item.id, file_key=key, rights_status="confirmed")
    )
    await session.commit()
    publication = await request_publication(session, item.id, None, channel.id, "auto", None)
    # Confirmed rights must NOT block auto mode (unlike unknown rights).
    assert publication.status == "approved"
    expected_caption = f"{item.title}\n\n{CLEAN_TEXT}"

    class PhotoBot:
        async def send_photo(self, chat_id, photo, caption=None, **kwargs):
            assert chat_id == "@photo"
            assert Path(photo.path) == tmp_path / key
            assert caption == expected_caption
            return FakeMessage()

        async def send_message(self, chat_id, text, **kwargs):  # pragma: no cover
            raise AssertionError("photo item must not use the text-only path")

    outcome = await process_pending_publications(PhotoBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    row = (
        await session.execute(
            select(ContentPublication.status, ContentPublication.published_message_id)
            .where(ContentPublication.id == publication.id)
        )
    ).first()
    assert row.status == "published"
    assert row.published_message_id == "777"


async def test_delivery_unconfirmed_photo_falls_back_to_text(
    session, session_factory
) -> None:
    """rights_status='unknown' asset → text-only delivery (never the photo)."""
    channel = await make_channel(session, code="telegram_uu", chat_id="@unknown")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/uu")
    session.add(
        MediaAsset(content_item_id=item.id, file_key="whatever.jpg",
                   rights_status="unknown")
    )
    await session.commit()
    # Unknown rights block auto → go through manual review approval.
    publication = await request_publication(
        session, item.id, None, channel.id, "manual_review", None
    )
    await set_publication_status(session, publication.id, "approved", None)

    class TextBot:
        async def send_message(self, chat_id, text, **kwargs):
            assert chat_id == "@unknown"
            return FakeMessage()

        async def send_photo(self, chat_id, photo, caption=None, **kwargs):  # pragma: no cover
            raise AssertionError("unconfirmed photo must not be sent")

    outcome = await process_pending_publications(TextBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}


async def test_delivery_missing_photo_file_fails(
    session, session_factory, monkeypatch, tmp_path
) -> None:
    """Confirmed asset whose stored file is gone → failed, NOT a silent
    text-only fallback: approved content must not be altered."""
    # Own storage root: the container cwd is not writable (non-root), so the
    # default ./media_storage would fail earlier with a different error.
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    channel = await make_channel(session, code="telegram_mm", chat_id="@missing")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/missing")
    session.add(
        MediaAsset(content_item_id=item.id, file_key="gone/vanished.jpg",
                   rights_status="confirmed")
    )
    await session.commit()
    publication = await request_publication(session, item.id, None, channel.id, "auto", None)

    class NoBot:
        async def send_photo(self, chat_id, photo, caption=None, **kwargs):  # pragma: no cover
            raise AssertionError("delivery must fail before the Telegram call")

        async def send_message(self, chat_id, text, **kwargs):  # pragma: no cover
            raise AssertionError("no text fallback for broken photo delivery")

    outcome = await process_pending_publications(NoBot(), session_factory)
    assert outcome == {"delivered": 0, "failed": 1}
    row = (
        await session.execute(
            select(ContentPublication.status, ContentPublication.blocked_reason)
            .where(ContentPublication.id == publication.id)
        )
    ).first()
    assert row.status == "failed"
    assert "gone/vanished.jpg" in row.blocked_reason
    # Operational failure: the row is `failed` (D-050: no re-queue — the
    # post is deleted and created anew).
    await reapprove(session_factory, publication.id)


async def test_gates_caption_truncation_blocks_auto(session) -> None:
    """Attribution beyond the 1024-char caption window on a PHOTO post →
    hard gate: auto/conditional blocked, manual_review allowed. Without a
    confirmed photo the same long text stays eligible for auto (text posts
    are capped at 4000, not 1024)."""
    from app.services.media_storage import save_media_file

    body = (
        "Красивые направления и отели к отпуску. "
        + "Планируйте отпуск заранее. " * 45
        + ATTRIBUTION_NOTE
    )
    item = await make_item(session, title="Длинный пост с фото", body=body)
    session.add(
        MediaAsset(content_item_id=item.id, file_key="x/ok.jpg",
                   rights_status="confirmed")
    )
    await session.commit()
    channel = await make_channel(session, code="telegram_cap", chat_id="@cap")
    blocked = await request_publication(session, item.id, None, channel.id, "auto", None)
    assert blocked.status == "blocked"
    assert "attribution beyond photo caption limit" in blocked.blocked_reason
    conditional = await request_publication(
        session, item.id, None, channel.id, "conditional", None
    )
    assert conditional.status == "blocked"
    manual = await request_publication(
        session, item.id, None, channel.id, "manual_review", None
    )
    assert manual.status == "pending"

    # Same long text, NO confirmed photo → the caption gate does not apply.
    no_photo = await make_item(session, title="Длинный текст без фото", body=body)
    channel2 = await make_channel(session, code="telegram_cap2", chat_id="@cap2")
    approved = await request_publication(session, no_photo.id, None, channel2.id, "auto", None)
    assert approved.status == "approved"


async def test_delivery_uses_latest_confirmed_asset(
    session, session_factory, monkeypatch, tmp_path
) -> None:
    """Group delivery is all-or-nothing: a missing file of ANY confirmed
    asset fails the whole publication (approved content must not be
    altered — no silent photo drops). Recovery is an explicit decision:
    deny the broken asset (PATCH rights), then deliver again → the newest
    remaining confirmed asset goes out."""
    from app.services.media_storage import save_media_file

    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    channel = await make_channel(session, code="telegram_na", chat_id="@latest")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/latest")
    stale = save_media_file(item.id, "stale.jpg", b"old")
    stale_asset = MediaAsset(
        content_item_id=item.id, file_key=stale, rights_status="confirmed"
    )
    session.add(stale_asset)
    await session.commit()
    (tmp_path / stale).unlink()  # the stale file is lost from storage

    fresh = save_media_file(item.id, "fresh.jpg", b"new")
    session.add(
        MediaAsset(content_item_id=item.id, file_key=fresh, rights_status="confirmed")
    )
    await session.commit()
    publication = await request_publication(session, item.id, None, channel.id, "auto", None)
    assert publication.status == "approved"

    class NoBot:
        async def send_media_group(self, chat_id, media, **kwargs):  # pragma: no cover
            raise AssertionError("must fail before the Telegram call")

        async def send_photo(self, chat_id, photo, caption=None, **kwargs):  # pragma: no cover
            raise AssertionError("must fail before the Telegram call")

        async def send_message(self, chat_id, text, **kwargs):  # pragma: no cover
            raise AssertionError("no text fallback for broken photo delivery")

    outcome = await process_pending_publications(NoBot(), session_factory)
    assert outcome == {"delivered": 0, "failed": 1}

    # Explicit recovery: deny the broken asset, deliver again → newest
    # remaining confirmed asset goes out as a single photo.
    stale_asset.rights_status = "denied"
    await session.commit()
    await reapprove(session_factory, publication.id)

    class LatestBot:
        async def send_photo(self, chat_id, photo, caption=None, **kwargs):
            assert Path(photo.path) == tmp_path / fresh
            return FakeMessage()

    outcome = await process_pending_publications(LatestBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    row = (
        await session.execute(
            select(ContentPublication.status).where(
                ContentPublication.id == publication.id
            )
        )
    ).first()
    assert row.status == "published"


async def test_delivery_media_group_multi_photo(
    session, session_factory, monkeypatch, tmp_path
) -> None:
    """2+ confirmed assets → one send_media_group: newest-first order,
    the gated caption on the FIRST item only (Telegram shows the first
    caption), never a text-only fallback."""
    from app.services.media_storage import save_media_file

    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    channel = await make_channel(session, code="telegram_grp", chat_id="@group")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/grp")
    keys = [save_media_file(item.id, f"p{i}.jpg", b"x") for i in range(3)]
    for key in keys:  # upload order → ascending ids; newest = keys[-1]
        session.add(
            MediaAsset(content_item_id=item.id, file_key=key,
                       rights_status="confirmed")
        )
    await session.commit()
    publication = await request_publication(session, item.id, None, channel.id, "auto", None)
    assert publication.status == "approved"
    expected_caption = f"{item.title}\n\n{CLEAN_TEXT}"

    class GroupBot:
        async def send_media_group(self, chat_id, media, **kwargs):
            assert chat_id == "@group"
            assert [Path(m.media.path) for m in media] == [
                tmp_path / k for k in reversed(keys)
            ]
            assert media[0].caption == expected_caption
            assert all(m.caption is None for m in media[1:])
            return [FakeMessage(), FakeMessage(), FakeMessage()]

        async def send_photo(self, chat_id, photo, caption=None, **kwargs):  # pragma: no cover
            raise AssertionError("multi-photo post must use send_media_group")

        async def send_message(self, chat_id, text, **kwargs):  # pragma: no cover
            raise AssertionError("multi-photo post must not fall back to text")

    outcome = await process_pending_publications(GroupBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    row = (
        await session.execute(
            select(
                ContentPublication.status,
                ContentPublication.published_message_id,
            ).where(ContentPublication.id == publication.id)
        )
    ).first()
    assert row.status == "published"
    assert row.published_message_id == "777"


async def test_delivery_media_group_missing_file_fails(
    session, session_factory, monkeypatch, tmp_path
) -> None:
    """One missing file in a group fails the WHOLE publication before any
    Telegram call — no partial sends, no text fallback."""
    from app.services.media_storage import save_media_file

    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    channel = await make_channel(session, code="telegram_grm", chat_id="@grmiss")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/grmiss")
    keys = [save_media_file(item.id, f"g{i}.jpg", b"x") for i in range(2)]
    for key in keys:
        session.add(
            MediaAsset(content_item_id=item.id, file_key=key,
                       rights_status="confirmed")
        )
    await session.commit()
    publication = await request_publication(session, item.id, None, channel.id, "auto", None)
    (tmp_path / keys[0]).unlink()  # oldest of the two goes missing

    class NoGroupBot:
        async def send_media_group(self, chat_id, media, **kwargs):  # pragma: no cover
            raise AssertionError("must fail before the Telegram call")

        async def send_photo(self, chat_id, photo, caption=None, **kwargs):  # pragma: no cover
            raise AssertionError("must fail before the Telegram call")

        async def send_message(self, chat_id, text, **kwargs):  # pragma: no cover
            raise AssertionError("no text fallback for broken photo delivery")

    outcome = await process_pending_publications(NoGroupBot(), session_factory)
    assert outcome == {"delivered": 0, "failed": 1}
    row = (
        await session.execute(
            select(ContentPublication.status, ContentPublication.blocked_reason)
            .where(ContentPublication.id == publication.id)
        )
    ).first()
    assert row.status == "failed"
    assert keys[0] in row.blocked_reason


async def test_delivery_media_group_caps_at_ten(
    session, session_factory, monkeypatch, tmp_path
) -> None:
    """Defensive delivery cap: even with 11 confirmed assets (only reachable
    via the rights registry, the upload endpoint caps at 10) exactly the 10
    newest are sent."""
    from app.services.media_storage import save_media_file

    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    channel = await make_channel(session, code="telegram_grc", chat_id="@grpcap")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/grpcap")
    keys = [save_media_file(item.id, f"c{i:02d}.jpg", b"x") for i in range(11)]
    for key in keys:
        session.add(
            MediaAsset(content_item_id=item.id, file_key=key,
                       rights_status="confirmed")
        )
    await session.commit()
    await request_publication(session, item.id, None, channel.id, "auto", None)

    class CappedBot:
        async def send_media_group(self, chat_id, media, **kwargs):
            assert len(media) == 10
            sent = {Path(m.media.path) for m in media}
            assert tmp_path / keys[0] not in sent  # oldest dropped
            assert tmp_path / keys[1] in sent
            assert tmp_path / keys[10] in sent
            return [FakeMessage()] * 10

    outcome = await process_pending_publications(CappedBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}



async def test_gates_caption_window_uses_translation_title(session) -> None:
    """The caption window is built from the PUBLISHED title (translation.title
    for translated posts — the same source as _publication_text), not
    item.title. A longer translation title shifts the window: attribution
    that fits the item.title window but not the translation one must be
    blocked (P1 gate-wave MVP-014; previously auto-published without the
    visible attribution)."""
    from app.models.content import ContentTranslation

    body = (
        "Красивые направления и отели к отпуску. "
        + "Планируйте отпуск заранее. " * 30
        + ATTRIBUTION_NOTE
    )
    item = await make_item(session, title="X", body=body)
    session.add(
        MediaAsset(content_item_id=item.id, file_key="x/t.jpg",
                   rights_status="confirmed")
    )
    await session.commit()
    long_title = "Лучшие направления и отели для вашего отпуска — подборка " * 7
    translation = ContentTranslation(
        content_item_id=item.id, language="en", title=long_title,
        body_text=body, status="approved",
    )
    session.add(translation)
    await session.commit()
    channel = await make_channel(session, code="telegram_trc", chat_id="@trcap")

    # Long translation title → the real caption window is shorter → blocked.
    blocked = await request_publication(
        session, item.id, translation.id, channel.id, "auto", None
    )
    assert blocked.status == "blocked"
    assert "attribution beyond photo caption limit" in blocked.blocked_reason

    # Short translation title → the window fits → eligible for auto.
    short_translation = ContentTranslation(
        content_item_id=item.id, language="ru", title="Отели и курорты",
        body_text=body, status="approved",
    )
    session.add(short_translation)
    await session.commit()
    ok = await request_publication(
        session, item.id, short_translation.id, channel.id, "auto", None
    )
    assert ok.status == "approved"


async def test_gates_income_claims_scan_translation_title(session) -> None:
    """Income-claims scan covers the PUBLISHED title: an income claim in a
    translation title is not auto-publishable (same source_title source)."""
    from app.models.content import ContentTranslation

    item = await make_item(session, body=CLEAN_TEXT)
    translation = ContentTranslation(
        content_item_id=item.id, language="ru",
        title="Гарантированный доход с каждого отпуска",
        body_text=CLEAN_TEXT, status="approved",
    )
    session.add(translation)
    await session.commit()
    channel = await make_channel(session, code="telegram_tri", chat_id="@trinc")
    blocked = await request_publication(
        session, item.id, translation.id, channel.id, "auto", None
    )
    assert blocked.status == "blocked"
    assert "income claims" in blocked.blocked_reason


async def test_delivery_partial_deny_leaves_group_of_remaining(
    session, session_factory, monkeypatch, tmp_path
) -> None:
    """Denying ONE asset of a three-photo group → delivery sends the group
    of the two remaining newest; denying another → single send_photo."""
    from app.services.media_storage import save_media_file

    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    channel = await make_channel(session, code="telegram_pd", chat_id="@partial")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/partial")
    keys = [save_media_file(item.id, f"d{i}.jpg", b"x") for i in range(3)]
    assets = []
    for key in keys:
        asset = MediaAsset(
            content_item_id=item.id, file_key=key, rights_status="confirmed"
        )
        assets.append(asset)
        session.add(asset)
    await session.commit()
    publication = await request_publication(session, item.id, None, channel.id, "auto", None)
    assert publication.status == "approved"

    # Deny the OLDEST asset before delivery → the group ships the remaining
    # two, newest first.
    assets[0].rights_status = "denied"
    await session.commit()

    class GroupOfTwoBot:
        async def send_media_group(self, chat_id, media, **kwargs):
            assert [Path(m.media.path) for m in media] == [
                tmp_path / keys[2], tmp_path / keys[1]
            ]  # newest two (oldest denied)
            assert media[0].caption == f"{item.title}\n\n{CLEAN_TEXT}"
            assert media[1].caption is None
            return [FakeMessage(), FakeMessage()]

        async def send_photo(self, chat_id, photo, caption=None, **kwargs):  # pragma: no cover
            raise AssertionError("two remaining must use send_media_group")

    outcome = await process_pending_publications(GroupOfTwoBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}

    # Deny one more → only keys[2] remains → single send_photo. Denied
    # assets soft-block auto (pre-existing MVP-008 gate), so the staff
    # flow is manual_review + explicit approve (append-only: the first
    # attempt stays published in the audit).
    assets[1].rights_status = "denied"
    await session.commit()
    second = await request_publication(session, item.id, None, channel.id, "manual_review", None)
    assert second.status == "pending"
    approved2 = await set_publication_status(session, second.id, "approved", None)
    assert approved2.status == "approved"

    class SingleBot:
        async def send_photo(self, chat_id, photo, caption=None, **kwargs):
            assert Path(photo.path) == tmp_path / keys[2]
            assert caption == f"{item.title}\n\n{CLEAN_TEXT}"
            return FakeMessage()

        async def send_media_group(self, chat_id, media, **kwargs):  # pragma: no cover
            raise AssertionError("one remaining must use send_photo")

    outcome = await process_pending_publications(SingleBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}


async def test_delivery_respects_channel_window(
    session, session_factory
) -> None:
    """MVP-016: a channel with a delivery window delivers approved
    publications ONLY inside the window (UTC); outside it the publication
    waits in `approved` with NO state change."""
    channel = await make_channel(session, code="telegram_wd", chat_id="@window")
    # Narrow window around "now" (UTC) so the test is time-independent,
    # clamped to [00:00, 23:59] — the delivery check is start <= now < end
    # and does NOT wrap around midnight (a start>end window never matches).
    from datetime import time as dtime, timedelta

    now_dt = datetime.now(timezone.utc)
    now = now_dt.time()
    start = (now_dt - timedelta(hours=1)).time()
    if start > now:  # the subtraction wrapped past midnight → clamp to day start
        start = dtime.min
    end = (now_dt + timedelta(hours=1)).time()
    if end < now:  # the addition wrapped past midnight → clamp to day end
        end = dtime(23, 59, 59)
    channel.publish_from = start
    channel.publish_to = end
    await session.commit()

    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/wd")
    publication = await request_publication(session, item.id, None, channel.id, "auto", None)

    class WindowBot:
        async def send_message(self, chat_id, text, **kwargs):
            assert chat_id == "@window"
            return FakeMessage()

    # Inside the window -> delivered.
    outcome = await process_pending_publications(WindowBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}

    # Second publication, window moved OUTSIDE now -> stays approved, no call.
    publication2 = await request_publication(session, item.id, None, channel.id, "manual_review", None)
    await set_publication_status(session, publication2.id, "approved", None)
    channel.publish_from = (datetime.combine(datetime.now(timezone.utc).date(), now) + timedelta(hours=2)).time()
    channel.publish_to = (datetime.combine(datetime.now(timezone.utc).date(), now) + timedelta(hours=3)).time()
    await session.commit()

    class NeverBot:
        async def send_message(self, chat_id, text, **kwargs):  # pragma: no cover
            raise AssertionError("outside the window nothing may be delivered")

    outcome = await process_pending_publications(NeverBot(), session_factory)
    assert outcome == {"delivered": 0, "failed": 0}
    row = (
        await session.execute(
            select(ContentPublication.status).where(
                ContentPublication.id == publication2.id
            )
        )
    ).first()
    assert row.status == "approved"  # waits for the window


# --- CTA deep links (D-035 Этап C) ---


async def test_request_publication_cta_creates_campaign_link(session) -> None:
    """cta_text → campaign ShareLink (source='publication',
    campaign='content-{item_id}') linked to the publication; without cta_text
    no link is created."""
    from app.models.marketing import ShareLink

    channel = await make_channel(session, code="telegram_cta", chat_id="@cta")
    channel.language = "ru"
    await session.commit()
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/cta")

    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None,
        cta_text="Хотите так же? Пишите мне",
    )
    assert publication.cta_text == "Хотите так же? Пишите мне"
    assert publication.cta_share_link_id is not None
    link = (
        await session.execute(
            select(ShareLink).where(ShareLink.id == publication.cta_share_link_id)
        )
    ).scalar_one()
    assert link.source == "publication"
    assert link.campaign == f"content-{item.id}"
    assert link.language == "ru"
    assert link.is_active is True

    plain = await request_publication(session, item.id, None, channel.id, "auto", None)
    assert plain.cta_text is None and plain.cta_share_link_id is None


async def test_delivery_appends_cta_line(session, session_factory) -> None:
    """Delivered text ends with 'CTA: https://t.me/{bot}?start={code}'."""
    from app.models.marketing import ShareLink
    from app.core.config import get_settings

    channel = await make_channel(session, code="telegram_cta2", chat_id="@cta2")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/cta2")
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None, cta_text="Подробности в боте",
    )
    link = (
        await session.execute(
            select(ShareLink).where(ShareLink.id == publication.cta_share_link_id)
        )
    ).scalar_one()

    captured: list[str] = []

    class CtaBot:
        async def send_message(self, chat_id, text, **kwargs):
            captured.append(text)
            return FakeMessage()

        async def send_photo(self, chat_id, photo, caption=None, **kwargs):
            captured.append(caption)
            return FakeMessage()

    outcome = await process_pending_publications(CtaBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    expected_tail = (
        f"Подробности в боте: "
        f"https://t.me/{get_settings().bot_username}?start={link.code}"
    )
    assert captured[0].endswith(expected_tail)


async def test_cta_returns_counted_from_touch_events(session) -> None:
    """TouchEvents through the CTA share link are the returns count basis
    (list_publications aggregates them)."""
    from app.models.marketing import ShareLink, TouchEvent

    channel = await make_channel(session, code="telegram_cta3", chat_id="@cta3")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/cta3")
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None, cta_text="Начать",
    )
    for tg in (111, 222, 111):  # same visitor twice — 3 touches, 2 visitors
        session.add(
            TouchEvent(
                share_link_id=publication.cta_share_link_id,
                telegram_user_id=tg,
                raw_payload=f"start={publication.cta_share_link_id}",
                source="publication",
            )
        )
    await session.commit()
    link = (
        await session.execute(
            select(ShareLink).where(ShareLink.id == publication.cta_share_link_id)
        )
    ).scalar_one()
    touches = (
        await session.execute(
            select(TouchEvent).where(TouchEvent.share_link_id == link.id)
        )
    ).scalars().all()
    assert len(touches) == 3


async def test_cta_income_claims_block(session) -> None:
    """CTA text is part of the published message, so the income-claims gate
    scans it too (QA D1 / invariant 4): auto/conditional hard-block."""
    channel = await make_channel(session, code="telegram_cta4", chat_id="@cta4")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/cta4")
    for mode in ("auto", "conditional"):
        publication = await request_publication(
            session, item.id, None, channel.id, mode, None,
            cta_text="Гарантированный доход — пишите",
        )
        assert publication.status == "blocked", mode
        assert "income claims detected in CTA" in publication.blocked_reason

    # clean CTA does not block
    ok = await request_publication(
        session, item.id, None, channel.id, "auto", None, cta_text="Пишите мне",
    )
    assert ok.status == "approved"


async def test_cta_blocked_publication_gets_no_link(session) -> None:
    """A blocked publication never delivers → no campaign ShareLink (QA D4)."""
    from app.models.marketing import ShareLink

    from sqlalchemy import func as sa_func

    channel = await make_channel(session, code="telegram_cta5", chat_id="@cta5")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/cta5")
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None,
        cta_text="Гарантированный доход",
    )
    assert publication.status == "blocked"
    assert publication.cta_share_link_id is None
    total = await session.scalar(select(sa_func.count()).select_from(ShareLink))
    assert total == 0


async def test_cta_whitespace_only_is_ignored(session) -> None:
    """Whitespace-only CTA is stored as None; no link, no line (QA D3)."""
    channel = await make_channel(session, code="telegram_cta6", chat_id="@cta6")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/cta6")
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None, cta_text="   ",
    )
    assert publication.cta_text is None
    assert publication.cta_share_link_id is None


async def test_cta_photo_caption_window_gate(session) -> None:
    """Photo post whose body does not leave room for the CTA line inside
    the 1024-char caption window is blocked (QA D2) — a truncated deep link
    must never go out silently."""
    channel = await make_channel(session, code="telegram_cta7", chat_id="@cta7")
    long_body = ("Путешествия и отели. независимый дистрибьютор. " * 30)
    item = await make_item(session, body=long_body.rstrip(),
                           external_url="https://example.com/cta7")
    session.add(MediaAsset(
        content_item_id=item.id, file_key="cta7.jpg", rights_status="confirmed",
    ))
    await session.commit()
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None, cta_text="Пишите мне",
    )
    assert publication.status == "blocked"
    assert "cta beyond photo caption limit" in publication.blocked_reason
    assert publication.cta_share_link_id is None

    # manual_review is hard-blocked too: a Telegram limit cannot be approved
    # by a human, and the reserve would cut the attribution marker
    pending_attempt = await request_publication(
        session, item.id, None, channel.id, "manual_review", None,
        cta_text="Пишите мне",
    )
    assert pending_attempt.status == "blocked"

    # short photo post with CTA passes
    short_item = await make_item(
        session, title="Короткий пост",
        body="Отдых мечты. независимый дистрибьютор",
        external_url="https://example.com/cta7b",
    )
    session.add(MediaAsset(
        content_item_id=short_item.id, file_key="cta7b.jpg",
        rights_status="confirmed",
    ))
    await session.commit()
    ok = await request_publication(
        session, short_item.id, None, channel.id, "auto", None, cta_text="Пишите мне",
    )
    assert ok.status == "approved" and ok.cta_share_link_id is not None


async def test_delivery_photo_caption_reserves_cta_space(
    session, session_factory, monkeypatch, tmp_path
) -> None:
    """Delivery-side reserve (D-035 Этап C, QA D2): a photo publication
    approved BEFORE its photo/body configuration (crafted row — the request
    path now blocks this case) still delivers the CTA deep link intact and
    never cuts it off mid-URL."""
    from app.services.media_storage import save_media_file
    from app.models.marketing import ShareLink
    from app.core.config import get_settings
    from app.services.links import generate_share_link_code as _gen

    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    channel = await make_channel(session, code="telegram_cta8", chat_id="@cta8")

    async def craft(body: str, code: str) -> tuple[ShareLink, ContentPublication]:
        item = await make_item(session, body=body, external_url=f"https://example.com/{code}")
        key = save_media_file(item.id, f"{code}.jpg", b"x")
        session.add(MediaAsset(
            content_item_id=item.id, file_key=key, rights_status="confirmed",
        ))
        link = ShareLink(
            code=_gen(), source="publication", campaign=f"content-{item.id}",
            language=None, referrer_type="system", is_active=True,
        )
        session.add(link)
        await session.flush()
        publication = ContentPublication(
            content_item_id=item.id, channel_id=channel.id, mode="auto",
            status="approved", cta_text="Подробности в боте",
            cta_share_link_id=link.id,
        )
        session.add(publication)
        await session.commit()
        await session.refresh(publication)
        return link, publication

    # body fits into the window together with the CTA → delivered intact
    link, publication = await craft(
        "Красивые направления к отпуску. " * 20 + "независимый дистрибьютор",
        "cta8",
    )

    captured: list[str] = []

    class PhotoBot:
        async def send_message(self, chat_id, text, **kwargs):  # pragma: no cover
            raise AssertionError("photo post must use send_photo")

        async def send_photo(self, chat_id, photo, caption=None, **kwargs):
            captured.append(caption)
            return FakeMessage()

        async def send_media_group(self, chat_id, media, **kwargs):  # pragma: no cover
            raise AssertionError("single photo must use send_photo")

    outcome = await process_pending_publications(PhotoBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    caption = captured[0]
    assert len(caption) <= 1024
    assert caption.endswith(
        f"Подробности в боте: "
        f"https://t.me/{get_settings().bot_username}?start={link.code}"
    )
    assert "независимый дистрибьютор" in caption

    # body does NOT fit with the CTA → delivery fails (attribution fail-safe),
    # never a silent caption without the attribution marker
    _link2, publication2 = await craft(
        "Красивые направления к отпуску. " * 40 + "независимый дистрибьютор",
        "cta8b",
    )
    outcome2 = await process_pending_publications(PhotoBot(), session_factory)
    assert outcome2 == {"delivered": 0, "failed": 1}
    row = (
        await session.execute(
            select(ContentPublication.blocked_reason).where(
                ContentPublication.id == publication2.id
            )
        )
    ).first()
    assert "attribution" in row.blocked_reason


async def test_reject_deactivates_cta_link(session) -> None:
    """Rejecting a pending CTA publication soft-deactivates its link (QA
    review: rejected publications must stop creating touch events)."""
    from app.models.marketing import ShareLink

    channel = await make_channel(session, code="telegram_cta9", chat_id="@cta9")
    item = await make_item(session, body=CLEAN_TEXT,
                           external_url="https://example.com/cta9")
    publication = await request_publication(
        session, item.id, None, channel.id, "manual_review", None,
        cta_text="Начать",
    )
    assert publication.status == "pending"
    rejected = await set_publication_status(
        session, publication.id, "rejected", None
    )
    assert rejected is not None and rejected.status == "rejected"
    link = (
        await session.execute(
            select(ShareLink).where(ShareLink.id == publication.cta_share_link_id)
        )
    ).scalar_one()
    assert link.is_active is False
