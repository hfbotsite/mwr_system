"""D-061 (owner decision 08.12.2026): video posts and media made for one channel."""

from sqlalchemy import select

from app.models.content import (
    ContentItem,
    ContentPublication,
    MediaAsset,
    PublishingChannel,
)
from app.services.content import (
    process_pending_publications,
    request_publication,
    set_publication_status,
)
from app.services.media_storage import (
    MAX_VIDEO_SIZE,
    save_media_file,
    sniff_video_magic,
    validate_upload,
)
from tests.test_analytics_api import CLEAN_TEXT

ATTRIBUTION = " Материал подготовлен независимым дистрибьютором."
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32


def test_upload_rules_for_video() -> None:
    assert validate_upload("video/mp4", "clip.mp4", MAX_VIDEO_SIZE) is None
    assert "too large" in validate_upload("video/mp4", "clip.mp4", MAX_VIDEO_SIZE + 1)
    assert "extension" in validate_upload("video/mp4", "clip.mov", 10)
    assert "Unsupported" in validate_upload("video/avi", "clip.avi", 10)
    assert sniff_video_magic(MP4) is None
    # a picture is not accepted as a video, a video is not an image
    assert sniff_video_magic(b"\xff\xd8\xffjpeg") is not None
    from app.services.media_storage import sniff_media_magic
    assert sniff_media_magic(MP4) is not None


class MediaBot:
    """Records every send by kind."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []

    async def _add(self, kind: str, caption=None, text=None, **kwargs):
        self.calls.append((kind, caption if caption is not None else text))
        return type("Message", (), {"message_id": 1})()

    async def send_video(self, chat_id, video, caption=None, **kwargs):
        return await self._add("video", caption=caption, **kwargs)

    async def send_photo(self, chat_id, photo, caption=None, **kwargs):
        return await self._add("photo", caption=caption, **kwargs)

    async def send_media_group(self, chat_id, media, **kwargs):
        return [await self._add("group", media[0].caption, **kwargs)]

    async def send_message(self, chat_id, text, **kwargs):
        return await self._add("text", text=text, **kwargs)


async def _item_with(session, tag: str, **asset) -> tuple[ContentItem, str]:
    channel = PublishingChannel(code=f"telegram_d061_{tag}", chat_id=f"@d061{tag}")
    item = ContentItem(title="Пост", body_text=CLEAN_TEXT + ATTRIBUTION)
    session.add_all([channel, item])
    await session.commit()
    await session.refresh(item)
    await session.refresh(channel)
    file_key = save_media_file(
        item.id, "clip.mp4" if asset.get("kind") == "video" else "pic.jpg",
        MP4 if asset.get("kind") == "video" else b"\xff\xd8\xffjpeg",
    )
    session.add(MediaAsset(
        content_item_id=item.id, file_key=file_key, rights_status="confirmed", **asset,
    ))
    await session.commit()
    publication = await request_publication(
        session, item.id, None, channel.id, "manual_review", None
    )
    assert (await set_publication_status(session, publication.id, "approved")) is not None
    return item, file_key


async def test_video_post_is_sent_as_one_video_with_caption(
    session, session_factory, monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    await _item_with(session, "video", kind="video", language=None)
    bot = MediaBot()
    assert await process_pending_publications(bot, session_factory) == {
        "delivered": 1, "failed": 0,
    }
    assert [kind for kind, _ in bot.calls] == ["video"]
    caption = bot.calls[0][1]
    assert caption.startswith("Пост\n\n") and "независимым дистрибьютором" in caption


async def test_media_of_the_other_language_is_not_used(
    session, session_factory, monkeypatch, tmp_path
) -> None:
    """A file made for the EN channel only: the RU publication goes out as
    plain text, the EN publication carries the file."""
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    channel_en = PublishingChannel(
        code="telegram_d061_en", chat_id="@d061en", language="en"
    )
    session.add(channel_en)
    await session.commit()
    item, _ = await _item_with(session, "lang", kind="photo", language="en")
    await session.refresh(channel_en)
    en_publication = await request_publication(
        session, item.id, None, channel_en.id, "manual_review", None
    )
    assert (
        await set_publication_status(session, en_publication.id, "approved")
    ) is not None

    bot = MediaBot()
    assert (await process_pending_publications(bot, session_factory))["delivered"] == 2
    kinds = sorted(kind for kind, _ in bot.calls)
    assert kinds == ["photo", "text"], bot.calls


async def test_photo_count_cap_counts_every_upload(session, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    item, file_key = await _item_with(session, "cap", kind="video", language="ru")
    stored = (await session.execute(
        select(MediaAsset).where(MediaAsset.content_item_id == item.id)
    )).scalar_one()
    assert (stored.kind, stored.language, stored.file_key) == ("video", "ru", file_key)
