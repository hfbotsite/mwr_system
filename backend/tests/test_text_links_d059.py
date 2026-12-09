"""D-059 (owner request 08.12.2026): `[label](url)` links in posts."""

from sqlalchemy import select

from app.models.content import ContentItem, ContentPublication, PublishingChannel
from app.services.content import (
    _delivery_text_problem,
    _link_entities,
    _publication_text_with_links,
    expand_text_links,
    process_pending_publications,
    request_publication,
)
from tests.test_analytics_api import CLEAN_TEXT

ATTRIBUTION = "Материал подготовлен независимым дистрибьютором."


def test_expand_keeps_the_label_and_hides_the_url() -> None:
    plain, spans = expand_text_links(
        "До [Подробности](https://t.me/wti_ru) и [[MWR]] после"
    )
    assert plain == "До Подробности и [[MWR]] после"
    assert spans == [(3, len("Подробности"), "https://t.me/wti_ru")]


def test_offsets_count_emoji_as_two_units() -> None:
    plain, spans = expand_text_links("🌍🌍 [тут](https://x.y/z)")
    assert plain == "🌍🌍 тут"
    assert spans[0][0] == 5  # 2 emoji (4 units) + a space


def test_a_span_cut_by_the_limit_is_dropped_whole() -> None:
    text = "ab ссыл"
    entities = _link_entities(text, [(0, 3, "https://a"), (3, 6, "https://b")])
    assert [(e.offset, e.url) for e in entities] == [(0, "https://a")]


def test_a_label_cut_before_the_cta_line_never_lands_on_it() -> None:
    """With a CTA line appended the body is cut: a label beyond the cut is
    dropped, it is not attached to the CTA text."""
    cta = "\n\nПодробности: https://t.me/bot?start=abc"
    caption = "Текст поста" + cta
    assert _link_entities(caption, [(5, 20, "https://gone.example")], cta) == []
    # a label that fits the body keeps its link
    (entity,) = _link_entities(caption, [(0, 5, "https://ok.example")], cta)
    assert (entity.offset, entity.length) == (0, 5)


def test_approval_measures_the_visible_text() -> None:
    """A post that fits only without the link markup is deliverable."""
    url = "https://example.com/" + "a" * 300
    body = "я" * (1024 - len("Пост") - 2 - len(ATTRIBUTION) - len("ссылка")) + ATTRIBUTION
    body = body[: -len("ссылка")] + f"[ссылка]({url})" + ATTRIBUTION
    assert _delivery_text_problem("Пост", body, True) is None


async def test_text_post_is_sent_with_text_link_entities(session, session_factory) -> None:
    channel = PublishingChannel(code="telegram_d059", chat_id="@d059")
    item = ContentItem(
        title="Пост",
        body_text=f"Читайте [обзор](https://example.com/review) — {ATTRIBUTION}",
    )
    session.add_all([channel, item])
    await session.commit()
    await session.refresh(item)
    await session.refresh(channel)
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None
    )
    assert publication.status == "approved"

    class Bot:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def send_message(self, chat_id, text, entities=None, **kwargs):
            self.calls.append({"text": text, "entities": entities or []})
            return type("Message", (), {"message_id": 1})()

    bot = Bot()
    assert await process_pending_publications(bot, session_factory) == {
        "delivered": 1, "failed": 0,
    }
    sent = bot.calls[0]
    assert sent["text"].startswith("Пост\n\nЧитайте обзор — ")
    assert "example.com" not in sent["text"]
    (entity,) = sent["entities"]
    assert (entity.type, entity.url) == ("text_link", "https://example.com/review")
    assert sent["text"].encode("utf-16-le")[entity.offset * 2:] .decode("utf-16-le").startswith("обзор")


def test_item_text_helpers_stay_consistent() -> None:
    plain, spans = expand_text_links("[a](https://x.y) b")
    assert plain == "a b" and len(spans) == 1
