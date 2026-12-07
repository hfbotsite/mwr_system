"""D-049 (owner request 07.12.2026): (1) an AI-generated post is capped at
1024 characters minus the attribution, so it fits as a Telegram photo
caption; (2) approving a post whose attribution does not fit under its
photo is refused with an explanation instead of ending in a failed
delivery."""

import json

import httpx
import pytest

from app.models.content import ContentPublication
from app.services.llm import (
    GENERATED_ATTRIBUTIONS,
    LLMAdapter,
    fit_generated_post,
    generated_post_budget,
)

from conftest import PROTECTED, bearer, make_user
from tests.test_analytics_api import CLEAN_TEXT

ATTRIBUTION = "Материал подготовлен независимым дистрибьютором MWR Life."
LONG_BODY = " ".join(
    f"Предложение номер {i} рассказывает о путешествиях." for i in range(1, 60)
)


# ---------- 1. AI generation budget ----------


def _provider(title: str, text: str, seen: list) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": json.dumps(
                        {"title": title, "text": text}, ensure_ascii=False
                    )}}
                ],
                "usage": {"total_tokens": 10},
            },
        )

    return httpx.MockTransport(handler)


async def test_generate_prompt_states_the_caption_budget(monkeypatch) -> None:
    import tests.test_llm_adapter as base

    base._enable_llm(monkeypatch)
    seen: list = []
    await LLMAdapter(
        transport=_provider("Заголовок", "Текст. " + ATTRIBUTION, seen)
    ).generate("Отдых осенью", "ru")
    system_prompt = seen[0]["messages"][0]["content"]
    stated = f"не более {generated_post_budget()} символов" in system_prompt
    assert stated, "the model must be told the photo-caption budget"
    longest = max(len(value) for value in GENERATED_ATTRIBUTIONS.values())
    assert generated_post_budget() == 1024 - longest - 2


async def test_generate_trims_a_long_draft_keeping_the_attribution(
    monkeypatch,
) -> None:
    import tests.test_llm_adapter as base

    base._enable_llm(monkeypatch)
    result = await LLMAdapter(
        transport=_provider(
            "Заголовок поста", LONG_BODY + "\n\n" + ATTRIBUTION, []
        )
    ).generate("Отдых осенью", "ru")
    size = len(result["title"]) + 2 + len(result["text"])
    fits = size <= 1024
    assert fits, f"generated post is {size} chars, the caption limit is 1024"
    assert result["text"].startswith("Предложение номер 1")
    assert result["text"].endswith(ATTRIBUTION)
    # Cut at a sentence boundary: no half sentence before the attribution.
    before = result["text"][: -len(ATTRIBUTION)].rstrip()
    assert before.endswith((".", "!", "?"))


async def test_fit_leaves_a_draft_that_fits_untouched() -> None:
    short = "Короткий текст. " + ATTRIBUTION
    assert fit_generated_post("Заголовок", short) == ("Заголовок", short)
    # A draft without the attribution is not the fitter's business.
    assert fit_generated_post("Заголовок", LONG_BODY) == ("Заголовок", LONG_BODY)


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


ATTRIBUTION_EN = "Material prepared by an independent distributor of MWR Life."
SENTENCES = " ".join(
    f"Предложение {i} про путешествия." for i in range(1, 70)
)


@pytest.mark.parametrize(
    "name, title, text, attribution",
    [
        ("marker word later in body", "Заголовок",
         SENTENCES + "\n\n" + ATTRIBUTION + "\n\nПутешествуйте независимо!",
         ATTRIBUTION),
        ("after exclamation", "Заголовок", SENTENCES + "! " + ATTRIBUTION, ATTRIBUTION),
        ("after question mark", "Заголовок", SENTENCES + "? " + ATTRIBUTION, ATTRIBUTION),
        ("after ellipsis", "Заголовок", SENTENCES + "… " + ATTRIBUTION, ATTRIBUTION),
        ("emoji body", "Заголовок", "🌍" * 600 + " " + ATTRIBUTION, ATTRIBUTION),
        ("no sentence boundary", "Заголовок", "Слово " * 300 + ATTRIBUTION, ATTRIBUTION),
        ("english attribution", "Title", "Sentence one. " * 150 + ATTRIBUTION_EN,
         ATTRIBUTION_EN),
        ("80-char title", "О" * 80, SENTENCES + "\n\n" + ATTRIBUTION, ATTRIBUTION),
        ("mixed text and emoji", "Заголовок",
         "Первое предложение. " + "🌍" * 500 + " " + ATTRIBUTION, ATTRIBUTION),
        ("attribution in the middle", "Заголовок",
         SENTENCES + "\n\n" + ATTRIBUTION + "\n\n" + SENTENCES, ATTRIBUTION),
    ],
)
def test_fit_edge_cases_keep_the_attribution_and_fit(name, title, text, attribution) -> None:
    """Review findings on the fitter: the real attribution must survive
    every shape (a marker word in the body, emoji counted in UTF-16 units,
    no sentence boundary, text after the attribution) and the result must
    pass the caption gate."""
    from app.services.content import _delivery_text_problem, _has_attribution

    out_title, out_text = fit_generated_post(title, text)
    fits = _utf16(out_title) + 2 + _utf16(out_text) <= 1024
    assert fits, f"{name}: result does not fit the caption"
    assert out_text.endswith(attribution), f"{name}: attribution lost"
    passes_gates = _has_attribution(out_text) and (
        _delivery_text_problem(out_title, out_text, True) is None
    )
    assert passes_gates, f"{name}: result fails the caption gate"
    if name == "no sentence boundary":
        cut = out_text[: -len(attribution)].rstrip()
        assert cut.endswith("…"), "a cut without a sentence boundary needs «…»"


# ---------- 2. Approval refused with an explanation ----------


async def _pending_photo_post(
    client: httpx.AsyncClient, owner: dict, tag: str, body: str
) -> tuple[int, int]:
    """(item id, publication id): a manual_review publication with one
    confirmed photo."""
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": f"telegram_d049_{tag}", "chat_id": f"@{tag}"},
        headers=bearer(owner["token"]),
    )
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Длинный пост", "body_text": body},
        headers=bearer(owner["token"]),
    )
    item_id = item.json()["id"]
    media = await client.post(
        f"/api/v1/content/items/{item_id}/media",
        json={"file_key": "d049.jpg", "rights_status": "confirmed"},
        headers=PROTECTED,
    )
    assert media.status_code == 201, media.text
    pub = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id,
              "channel_id": channel.json()["id"], "mode": "manual_review"},
        headers=bearer(owner["token"]),
    )
    assert pub.status_code == 201, pub.text
    assert pub.json()["status"] == "pending"
    return item_id, pub.json()["id"]


async def test_approval_refused_when_the_attribution_does_not_fit_under_a_photo(
    client: httpx.AsyncClient, session
) -> None:
    owner = await make_user(client, "owner-d049@example.com", role_codes=["owner"])
    _, pub_id = await _pending_photo_post(client, owner, "d049", LONG_BODY + "\n\n" + ATTRIBUTION)

    res = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 422, res.text
    assert "под фото не доставится" in res.json()["detail"]
    row = await session.get(ContentPublication, pub_id)
    await session.refresh(row)
    stays_pending = row.status == "pending" and row.approved_text_hash is None
    assert stays_pending, "a refused approval must leave the row pending"


async def test_approval_passes_once_the_photo_is_removed(
    client: httpx.AsyncClient, session
) -> None:
    """The way out named in the refusal: the long text is refused while
    the photo is confirmed, then approved after the photo is dropped."""
    owner = await make_user(client, "owner-d049b@example.com", role_codes=["owner"])
    item_id, pub_id = await _pending_photo_post(
        client, owner, "d049b", LONG_BODY + "\n\n" + ATTRIBUTION
    )
    url = f"/api/v1/content/publications/{pub_id}/approve"

    refused = await client.post(url, headers=bearer(owner["token"]))
    assert refused.status_code == 422, refused.text

    assets = await client.get(
        f"/api/v1/media/assets?content_item_id={item_id}", headers=PROTECTED
    )
    assert assets.status_code == 200, assets.text
    media_id = assets.json()[0]["id"]
    denied = await client.patch(
        f"/api/v1/media/{media_id}",
        json={"rights_status": "denied"},
        headers=PROTECTED,
    )
    assert denied.status_code == 200, denied.text

    approved = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve",
        headers=bearer(owner["token"]),
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"


async def test_long_text_post_without_photo_is_approved(
    client: httpx.AsyncClient
) -> None:
    """Text posts allow 4096 characters: no photo, no caption window."""
    owner = await make_user(client, "owner-d049c@example.com", role_codes=["owner"])
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "telegram_d049_txt", "chat_id": "@d049txt"},
        headers=bearer(owner["token"]),
    )
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Длинный текст без фото", "body_text": CLEAN_TEXT + " " + LONG_BODY + "\n\n" + ATTRIBUTION},
        headers=bearer(owner["token"]),
    )
    pub = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item.json()["id"],
              "channel_id": channel.json()["id"], "mode": "manual_review"},
        headers=bearer(owner["token"]),
    )
    res = await client.post(
        f"/api/v1/content/publications/{pub.json()['id']}/approve",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 200, res.text


async def _pending_post(client, owner, tag, body, photo):
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": f"telegram_d049_{tag}", "chat_id": f"@{tag}"},
        headers=bearer(owner["token"]),
    )
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Пост", "body_text": body},
        headers=bearer(owner["token"]),
    )
    item_id = item.json()["id"]
    if photo:
        media = await client.post(
            f"/api/v1/content/items/{item_id}/media",
            json={"file_key": "d049.jpg", "rights_status": "confirmed"},
            headers=PROTECTED,
        )
        assert media.status_code == 201, media.text
    pub = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id,
              "channel_id": channel.json()["id"], "mode": "manual_review"},
        headers=bearer(owner["token"]),
    )
    assert pub.status_code == 201, pub.text
    return item_id, pub.json()["id"]


async def test_approval_refused_when_the_attribution_is_missing(
    client: httpx.AsyncClient
) -> None:
    """A post without the attribution can never be delivered (fail-safe):
    approval says so instead of letting the delivery fail later."""
    owner = await make_user(client, "owner-d049d@example.com", role_codes=["owner"])
    _, pub_id = await _pending_post(client, owner, "d049d", "Текст без приписки.", False)
    res = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 422, res.text
    assert "нет обязательной приписки" in res.json()["detail"]


async def test_approval_refused_for_a_text_post_beyond_the_message_window(
    client: httpx.AsyncClient
) -> None:
    """Text posts are cut at 4000 characters at delivery: when the
    attribution falls beyond that, approval is refused with the reason."""
    owner = await make_user(client, "owner-d049e@example.com", role_codes=["owner"])
    body = "Абзац текста. " * 400 + "\n\n" + ATTRIBUTION
    _, pub_id = await _pending_post(client, owner, "d049e", body, False)
    res = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 422, res.text
    assert "длиннее лимита Telegram" in res.json()["detail"]


async def test_approval_refused_for_an_emoji_heavy_photo_post(
    client: httpx.AsyncClient, session
) -> None:
    """Telegram counts the caption limit in UTF-16 code units: an
    emoji-heavy post that is short in characters still does not fit."""
    owner = await make_user(client, "owner-d049f@example.com", role_codes=["owner"])
    _, pub_id = await _pending_photo_post(
        client, owner, "d049f", "🌍" * 1010 + " " + ATTRIBUTION
    )
    res = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 422, res.text
    assert "под фото не доставится" in res.json()["detail"]


async def test_approval_uses_the_translation_text(client: httpx.AsyncClient, session) -> None:
    """The check runs on the text that will actually be delivered: a short
    item with a long translation is refused."""
    owner = await make_user(client, "owner-d049g@example.com", role_codes=["owner"])
    item_id, pub_id = await _pending_photo_post(
        client, owner, "d049g", CLEAN_TEXT
    )
    translation = await client.post(
        f"/api/v1/content/items/{item_id}/translations",
        json={"language": "en", "title": "Long EN",
              "body_text": LONG_BODY + "\n\nMaterial prepared by an independent distributor of MWR Life."},
        headers=bearer(owner["token"]),
    )
    assert translation.status_code == 201, translation.text
    channel_id = (await session.get(ContentPublication, pub_id)).channel_id
    translated = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "translation_id": translation.json()["id"],
              "channel_id": channel_id, "mode": "manual_review"},
        headers=bearer(owner["token"]),
    )
    assert translated.status_code == 201, translated.text
    res = await client.post(
        f"/api/v1/content/publications/{translated.json()['id']}/approve",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 422, res.text
    assert "под фото не доставится" in res.json()["detail"]


# ---------- 3. Review / QA round 2 ----------


def test_fit_attribution_in_the_middle_of_a_line() -> None:
    """The sentence continuing after the attribution on the same line is
    body text: it must not be taken for the attribution."""
    tail = "Дальше идёт ещё текст поста. " * 60
    out_title, out_text = fit_generated_post(
        "Заголовок",
        "Первое предложение о путешествии. " + ATTRIBUTION + " " + tail,
    )
    assert _utf16(out_title) + 2 + _utf16(out_text) <= 1024
    assert out_text.startswith("Первое предложение о путешествии.")
    assert out_text.endswith(ATTRIBUTION)


def test_fit_unknown_attribution_wording_beats_a_marker_word_later() -> None:
    """An attribution wording the fitter does not know is still kept; a
    marker word in a LATER sentence must not replace it."""
    out_title, out_text = fit_generated_post(
        "Заголовок",
        "Первое предложение. " + "Слово " * 400
        + "\n\nПодготовлено независимым дистрибьютором. Путешествуйте независимо!",
    )
    assert _utf16(out_title) + 2 + _utf16(out_text) <= 1024
    assert out_text.endswith("Подготовлено независимым дистрибьютором.")


def test_fit_cut_without_a_boundary_ends_on_a_whole_word() -> None:
    _, out_text = fit_generated_post("Заголовок", "Слово " * 300 + ATTRIBUTION)
    cut = out_text[: -len(ATTRIBUTION)].rstrip()
    assert cut.endswith("…")
    assert "Сло…" not in cut


async def test_generate_prompt_counts_the_title_in_the_budget(monkeypatch) -> None:
    import tests.test_llm_adapter as base

    base._enable_llm(monkeypatch)
    seen: list = []
    await LLMAdapter(
        transport=_provider("Заголовок", "Текст. " + ATTRIBUTION, seen)
    ).generate("Отдых осенью", "ru")
    rule = seen[0]["messages"][0]["content"]
    assert "заголовок и текст поста без приписки вместе" in rule


async def _pending_cta_photo_post(client, owner, tag, body):
    """A pending manual_review post with a CTA line and one confirmed
    photo (the photo is added AFTER the request, so the request-time gate
    did not see it)."""
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": f"telegram_d049_{tag}", "chat_id": f"@{tag}"},
        headers=bearer(owner["token"]),
    )
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Длинный пост", "body_text": body},
        headers=bearer(owner["token"]),
    )
    item_id = item.json()["id"]
    pub = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "channel_id": channel.json()["id"],
              "mode": "manual_review", "cta_text": "У" * 110},
        headers=bearer(owner["token"]),
    )
    assert pub.status_code == 201, pub.text
    media = await client.post(
        f"/api/v1/content/items/{item_id}/media",
        json={"file_key": "d049.jpg", "rights_status": "confirmed"},
        headers=PROTECTED,
    )
    assert media.status_code == 201, media.text
    return item_id, pub.json()["id"]


async def test_approval_counts_the_cta_line(
    client: httpx.AsyncClient, session
) -> None:
    """The CTA line is appended inside the caption window: a body that
    fits alone but not next to the line is refused."""
    from app.services.content import _cta_suffix, _cta_suffix_reserve

    body = "Слово " * 400
    body = body[: 1024 - len("Длинный пост") - 2 - len(ATTRIBUTION) - 1].rstrip()
    body += " " + ATTRIBUTION
    assert len("Длинный пост") + 2 + len(body) <= 1024
    assert len(body) + _cta_suffix_reserve(110) > 1024 - len("Длинный пост") - 2
    owner = await make_user(client, "owner-d049h@example.com", role_codes=["owner"])
    _, pub_id = await _pending_cta_photo_post(client, owner, "d049h", body)

    res = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 422, res.text
    assert "под фото не доставится" in res.json()["detail"]
    row = await session.get(ContentPublication, pub_id)
    await session.refresh(row)
    assert row.status == "pending"
    # The refusal counts the line as it will be appended.
    from app.models.marketing import ShareLink

    link = await session.get(ShareLink, row.cta_share_link_id)
    suffix = _cta_suffix(row.cta_text, link.code)
    seen = len("Длинный пост") + 2 + len(body) + len(suffix)  # as delivered
    assert seen > 1024
    assert f"({seen} знаков сейчас)" in res.json()["detail"]


async def test_approval_refused_when_emoji_push_the_delivered_caption_over(
    client: httpx.AsyncClient
) -> None:
    """The attribution sits inside the first 1024 units, but the caption
    delivery sends (cut in characters) is longer than 1024 units."""
    owner = await make_user(client, "owner-d049i@example.com", role_codes=["owner"])
    body = "🌍" * 470 + " " + ATTRIBUTION + " " + "🌍" * 30
    _, pub_id = await _pending_photo_post(client, owner, "d049i", body)
    assert _utf16("Длинный пост") + 2 + _utf16(body) > 1024

    res = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 422, res.text
    assert "под фото не доставится" in res.json()["detail"]


async def test_listing_marks_a_post_whose_photo_came_after_the_request(
    client: httpx.AsyncClient
) -> None:
    """The request-time reason cannot know about a photo added later: the
    listing reports the delivery problem at read time."""
    owner = await make_user(client, "owner-d049j@example.com", role_codes=["owner"])
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "telegram_d049_d049j", "chat_id": "@d049j"},
        headers=bearer(owner["token"]),
    )
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Длинный пост",
              "body_text": LONG_BODY + "\n\n" + ATTRIBUTION},
        headers=bearer(owner["token"]),
    )
    item_id = item.json()["id"]
    pub = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "channel_id": channel.json()["id"],
              "mode": "manual_review"},
        headers=bearer(owner["token"]),
    )
    pub_id = pub.json()["id"]
    # Long text without a photo is deliverable: no reason at request time.
    assert "caption limit" not in (pub.json()["blocked_reason"] or "")

    media = await client.post(
        f"/api/v1/content/items/{item_id}/media",
        json={"file_key": "d049.jpg", "rights_status": "confirmed"},
        headers=PROTECTED,
    )
    assert media.status_code == 201, media.text

    listing = await client.get(
        "/api/v1/content/publications", headers=bearer(owner["token"])
    )
    row = [p for p in listing.json()["items"] if p["id"] == pub_id][0]
    assert row["status"] == "pending"
    assert "attribution beyond photo caption limit" in row["blocked_reason"]
    refused = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve",
        headers=bearer(owner["token"]),
    )
    assert refused.status_code == 422, refused.text


def test_fit_leaves_a_draft_that_opens_with_the_attribution() -> None:
    """Nothing to cut before the attribution: the draft is returned as is
    and the approval check refuses it."""
    text = ATTRIBUTION + " " + "Слово " * 300
    assert fit_generated_post("Заголовок", text) == ("Заголовок", text)


async def test_listing_replaces_the_request_time_caption_reason(
    client: httpx.AsyncClient
) -> None:
    """The photo is gone since the request: the listing no longer reports
    the caption reason, although the stored row still has it."""
    owner = await make_user(client, "owner-d049k@example.com", role_codes=["owner"])
    item_id, pub_id = await _pending_photo_post(
        client, owner, "d049k", LONG_BODY + "\n\n" + ATTRIBUTION
    )
    assets = await client.get(
        f"/api/v1/media/assets?content_item_id={item_id}", headers=PROTECTED
    )
    denied = await client.patch(
        f"/api/v1/media/{assets.json()[0]['id']}",
        json={"rights_status": "denied"},
        headers=PROTECTED,
    )
    assert denied.status_code == 200, denied.text

    listing = await client.get(
        "/api/v1/content/publications", headers=bearer(owner["token"])
    )
    row = [p for p in listing.json()["items"] if p["id"] == pub_id][0]
    assert row["status"] == "pending"
    assert row["blocked_reason"] is None
