"""Independent QA gate for D-049 (caption budget for AI generation +
approval refusal when the attribution does not fit under a photo).

Every test here was written against the acceptance criteria, not against
the implementation. A test marked ``xfail`` documents an accepted design
decision (see its reason); it is not an open defect.
"""

import json

import httpx
import pytest

from app.models.content import ContentItem, ContentPublication
from app.models.marketing import ShareLink
from app.services.content import (
    ATTRIBUTION_MARKERS,
    MWR_TOKEN,
    MWR_TOKEN_RESERVE,
    TELEGRAM_CAPTION_LIMIT,
    _cta_suffix,
    _delivery_text_problem,
    _delivery_window_problem,
    _snapshot_hash,
    process_pending_publications,
    set_publication_status,
)
from app.services.llm import (
    GENERATED_ATTRIBUTIONS,
    LLMAdapter,
    fit_generated_post,
    generated_post_budget,
)

from conftest import PROTECTED, bearer, make_user

RU = GENERATED_ATTRIBUTIONS["ru"]
EN = GENERATED_ATTRIBUTIONS["en"]
LONG_BODY = " ".join(
    f"Предложение номер {i} рассказывает о путешествиях." for i in range(1, 60)
)
TITLE_80 = "З" * 80


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _size(title: str, text: str) -> int:
    """Telegram measures its caption limit in UTF-16 code units."""
    return _utf16(title) + 2 + _utf16(text)


def _marker_in_window(title: str, text: str) -> bool:
    window = f"{title}\n\n{text}".lower()
    return any(marker in window[:TELEGRAM_CAPTION_LIMIT] for marker in ATTRIBUTION_MARKERS)


def _check_fitted(source: str, title: str, text: str) -> None:
    """Invariants of a trimmed draft (criterion B)."""
    assert _size(title, text) <= TELEGRAM_CAPTION_LIMIT, _size(title, text)
    assert text.startswith(source[:30])  # the draft still opens with the first sentence
    assert text.endswith(RU) or text.endswith(EN)
    tail = RU if text.endswith(RU) else EN
    before = text[: -len(tail)].rstrip()
    assert before and before[0] == source[0]
    # Criterion K: a fitted draft must be approvable under a photo.
    assert _delivery_text_problem(title, text, True) is None
    return before


# ---------- A. generation prompt ----------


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


@pytest.mark.parametrize("language", ["ru", "en"])
async def test_qa_a_prompt_states_the_budget_in_the_captured_request(
    monkeypatch, language: str
) -> None:
    import tests.test_llm_adapter as base

    base._enable_llm(monkeypatch)
    seen: list = []
    await LLMAdapter(
        transport=_provider("Заголовок", "Текст. " + RU, seen)
    ).generate("Отдых осенью", language)
    system_message = seen[0]["messages"][0]
    assert system_message["role"] == "system"
    assert "не более 962 символов" in system_message["content"]
    # Round-2 fix: the budget is labelled as covering title AND text.
    assert (
        "заголовок и текст поста без приписки вместе — не более 962 символов"
        in system_message["content"]
    )
    longest = max(len(value) for value in GENERATED_ATTRIBUTIONS.values())
    assert longest == 60
    assert generated_post_budget() == 1024 - longest - 2 == 962


async def test_qa_a_generate_endpoint_returns_a_fitted_draft(
    client: httpx.AsyncClient, monkeypatch
) -> None:
    """The Studio path: POST /content/generate must hand the form a draft
    that fits under a photo."""
    import app.api.v1.content as content_module
    import tests.test_llm_adapter as base

    base._enable_llm(monkeypatch)
    monkeypatch.setattr(
        content_module,
        "get_llm_adapter",
        lambda: LLMAdapter(
            transport=_provider(TITLE_80, LONG_BODY + "\n\n" + EN, [])
        ),
    )
    owner = await make_user(client, "qa-d049-gen@example.com", role_codes=["owner"])
    res = await client.post(
        "/api/v1/content/generate",
        json={"prompt": "Отдых осенью", "language": "en"},
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert _size(data["title"], data["text"]) <= 1024


# ---------- B. fitting ----------


@pytest.mark.parametrize("title", ["Заголовок", TITLE_80, "О" * 100])
def test_qa_b_long_output_is_cut_at_a_sentence_and_fits(title: str) -> None:
    for separator in ("\n\n", " "):  # blank line OR same line after a sentence
        out_title, out_text = fit_generated_post(
            title, LONG_BODY + separator + RU
        )
        assert out_title == title
        before = _check_fitted(LONG_BODY, out_title, out_text)
        assert before.endswith((". ", ".", "!", "?")) and len(before) > 400


def test_qa_b_english_attribution_is_kept_intact() -> None:
    out_title, out_text = fit_generated_post("Title", LONG_BODY + "\n\n" + EN)
    before = _check_fitted(LONG_BODY, out_title, out_text)
    assert out_text.endswith("\n\n" + EN)
    assert before.endswith(".")


@pytest.mark.parametrize(
    "title, text",
    [
        ("Заголовок", "Короткий текст. " + RU),
        # exactly the budget and one char over it still fit the raw caption
        ("T", "я" * (962 - 5 - len(RU)) + "\n\n" + RU),
        ("T", "x" * (963 - 5 - len(RU)) + "\n\n" + RU),
        ("T", LONG_BODY[: TELEGRAM_CAPTION_LIMIT - 2 - len("T")]),
    ],
)
def test_qa_b_draft_that_fits_is_byte_identical(title: str, text: str) -> None:
    assert fit_generated_post(title, text) == (title, text)


@pytest.mark.parametrize(
    "text",
    [
        LONG_BODY,
        LONG_BODY + "\n\nПутешествия хороши",
        "",
    ],
)
def test_qa_b_output_without_attribution_marker_is_untouched(text: str) -> None:
    assert fit_generated_post("Заголовок", text) == ("Заголовок", text)


def test_qa_b_attribution_in_the_middle_on_its_own_paragraphs() -> None:
    """Body, then the attribution, then more body on separate lines: the
    text after the attribution is dropped, the draft fits."""
    source = LONG_BODY[:900] + "\n\n" + RU + "\n\n" + LONG_BODY[:900]
    out_title, out_text = fit_generated_post("Заголовок", source)
    assert _size(out_title, out_text) <= TELEGRAM_CAPTION_LIMIT
    assert out_text.startswith("Предложение номер 1")
    assert out_text.endswith("\n\n" + RU)


def test_qa_b_attribution_in_the_middle_followed_by_body_on_the_same_line() -> None:
    """Round-2 fix: the sentence continuing after the attribution on the
    same line is body, not part of the attribution."""
    source = "Первое предложение о путешествии. " + RU + " " + (
        "Дальше идёт ещё текст поста. " * 60
    ).strip()
    out_title, out_text = fit_generated_post("Заголовок", source)
    assert _size(out_title, out_text) <= TELEGRAM_CAPTION_LIMIT, _size(out_title, out_text)
    assert out_text.startswith("Первое предложение о путешествии.")
    assert out_text.endswith("\n\n" + RU)
    assert _delivery_text_problem(out_title, out_text, True) is None


def test_qa_b_emoji_are_counted_in_utf16_units() -> None:
    source = "Первое предложение. " + "🌍" * 500 + " " + RU
    out_title, out_text = fit_generated_post("Заголовок", source)
    assert _size(out_title, out_text) <= TELEGRAM_CAPTION_LIMIT
    assert out_text.endswith("\n\n" + RU)
    assert out_text.startswith("Первое предложение. ")


@pytest.mark.parametrize(
    "body",
    [
        ("Слова без точек и знаков " * 200).strip(),
        "Короткое первое предложение. " + ("длинное слово без точки " * 200).strip(),
    ],
    ids=["no-terminator-at-all", "terminator-only-in-the-first-half"],
)
def test_qa_b_cut_without_a_sentence_boundary_ends_with_an_ellipsis(body: str) -> None:
    """Documented in D-049: without a sentence boundary the cut ends with
    «…» (criterion B's «sentence terminator» is not achievable here), and
    since round 2 it ends on a whole word."""
    out_title, out_text = fit_generated_post("Заголовок", body + "\n\n" + RU)
    before = _check_fitted(body, out_title, out_text)
    assert _size(out_title, out_text) <= TELEGRAM_CAPTION_LIMIT
    assert before.endswith("…"), repr(before[-20:])
    assert out_text.endswith("\n\n" + RU)
    # Whole word before the ellipsis: the body is built of repeated words.
    cut_word = before[:-1].rsplit(" ", 1)[-1]
    assert cut_word in body.split(" "), cut_word


@pytest.mark.parametrize(
    "name, source",
    [
        ("marker-word-after-the-attribution",
         LONG_BODY + "\n\n" + RU + "\n\nПутешествуйте независимо!"),
        ("marker-word-before-the-attribution",
         "Путешествуйте самостоятельно и независимо. " + LONG_BODY + "\n\n" + RU),
        ("attribution-after-exclamation", LONG_BODY[:-1] + "! " + RU),
        ("attribution-after-question", LONG_BODY[:-1] + "? " + RU),
        ("attribution-after-ellipsis", LONG_BODY[:-1] + "… " + RU),
        ("emoji-body", "🌍" * 600 + " " + RU),
        ("no-boundary", "Слово " * 300 + RU),
        ("english-attribution", "Sentence one. " * 150 + EN),
        ("attribution-in-the-middle", LONG_BODY[:900] + "\n\n" + RU + "\n\n" + LONG_BODY[:900]),
        ("unknown-attribution-wording",
         LONG_BODY + "\n\nАвтор — независимый дистрибьютор Travel Advantage."),
    ],
)
def test_qa_k_fitter_edge_cases_keep_the_attribution_and_fit(name: str, source) -> None:
    title = TITLE_80  # every case carries an 80-character title
    out_title, out_text = fit_generated_post(title, source)
    assert out_title == title
    assert _size(out_title, out_text) <= TELEGRAM_CAPTION_LIMIT, _size(out_title, out_text)
    assert _delivery_text_problem(out_title, out_text, True) is None
    attribution = EN if name == "english-attribution" else RU
    body = source[: -len(attribution)].rstrip()
    assert body  # every listed case has a body before the attribution
    if name == "unknown-attribution-wording":
        assert out_text.endswith("Автор — независимый дистрибьютор Travel Advantage.")
        return
    assert out_text.startswith(body[:30])
    assert out_text.endswith("\n\n" + attribution)
    if name == "no-boundary":  # documented: a cut without a boundary ends with «…»
        assert out_text[: -len(RU)].rstrip().endswith("…")
    else:
        assert out_text[: -len(attribution)].rstrip()[-1] in (".", "!", "?", "…")


def test_qa_b_mwr_token_draft_passes_the_approval_check_but_not_the_request_gate() -> None:
    """The fitter and the approval check (D-049) count the token as it is
    delivered («MWR Life»); the request-time caption gate (D-044) reserves
    500 characters per token — the same draft is deliverable yet gated."""
    source = MWR_TOKEN + " " + ("Слово " * 150) + RU
    out_title, out_text = fit_generated_post("Заголовок", source)
    assert _size(out_title, out_text) <= TELEGRAM_CAPTION_LIMIT
    assert _delivery_text_problem(out_title, out_text, True) is None
    reserved = f"{out_title}\n\n{out_text.replace(MWR_TOKEN, MWR_TOKEN_RESERVE)}"
    assert not _marker_in_window(out_title, reserved)


# ---------- D. approval refused with an explanation ----------


async def _owner(client: httpx.AsyncClient, tag: str) -> dict:
    return await make_user(client, f"qa-d049-{tag}@example.com", role_codes=["owner"])


async def _channel(client: httpx.AsyncClient, owner: dict, tag: str) -> int:
    res = await client.post(
        "/api/v1/content/channels",
        json={"code": f"telegram_qa_d049_{tag}"[:32], "chat_id": f"@qa_d049_{tag}"},
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


async def _item(client: httpx.AsyncClient, owner: dict, title: str, body: str) -> int:
    res = await client.post(
        "/api/v1/content/items",
        json={"title": title, "body_text": body},
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


async def _photo(client: httpx.AsyncClient, item_id: int, rights: str = "confirmed") -> int:
    res = await client.post(
        f"/api/v1/content/items/{item_id}/media",
        json={"file_key": f"qa_d049_{item_id}.jpg", "rights_status": rights},
        headers=PROTECTED,
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


async def _publication(
    client: httpx.AsyncClient,
    owner: dict,
    item_id: int,
    channel_id: int,
    mode: str = "manual_review",
    translation_id: int | None = None,
    cta_text: str | None = None,
) -> dict:
    payload = {
        "content_item_id": item_id,
        "channel_id": channel_id,
        "mode": mode,
        "cta_text": cta_text,
    }
    if translation_id is not None:
        payload["translation_id"] = translation_id
    res = await client.post(
        "/api/v1/content/publications", json=payload, headers=bearer(owner["token"])
    )
    assert res.status_code == 201, res.text
    return res.json()


async def _pending_photo_post(
    client: httpx.AsyncClient, tag: str, body: str
) -> tuple[dict, int, int]:
    """Owner, item id, publication id: manual_review + one confirmed photo."""
    owner = await _owner(client, tag)
    channel_id = await _channel(client, owner, tag)
    item_id = await _item(client, owner, "Длинный пост", body)
    await _photo(client, item_id)
    publication = await _publication(client, owner, item_id, channel_id)
    assert publication["status"] == "pending"
    return owner, item_id, publication["id"]


async def _row(session_factory, publication_id: int) -> ContentPublication:
    async with session_factory() as db:
        row = await db.get(ContentPublication, publication_id)
        assert row is not None
        return row


async def test_qa_d_approve_refused_item_language(
    client: httpx.AsyncClient, session_factory
) -> None:
    owner, _, pub_id = await _pending_photo_post(client, "d1", LONG_BODY + "\n\n" + RU)
    before = await _row(session_factory, pub_id)
    assert "caption limit" in before.blocked_reason

    # httpx ASGITransport re-raises any unhandled server exception into the
    # test, so a 422 response proves the handler raised no exception.
    res = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 422, res.text
    detail = res.json()["detail"]
    assert "под фото не доставится" in detail
    assert "Сократите текст или уберите фото" in detail
    assert str(_size("Длинный пост", LONG_BODY + "\n\n" + RU)) in detail

    row = await _row(session_factory, pub_id)
    assert row.status == "pending"
    assert row.approved_text_hash is None
    assert row.published_message_id is None
    assert row.updated_at == before.updated_at
    # Nothing half-changed: the request's CTA link (if any) is untouched.
    listing = await client.get(
        "/api/v1/content/publications", headers=bearer(owner["token"])
    )
    assert listing.status_code == 200
    assert [p for p in listing.json()["items"] if p["id"] == pub_id][0]["status"] == "pending"

    # Reject still works for the same row.
    rejected = await client.post(
        f"/api/v1/content/publications/{pub_id}/reject", headers=bearer(owner["token"])
    )
    assert rejected.status_code == 200, rejected.text
    assert (await _row(session_factory, pub_id)).status == "rejected"


async def test_qa_d_approve_refusal_leaves_the_cta_link_active(
    client: httpx.AsyncClient, session_factory
) -> None:
    owner = await _owner(client, "d2")
    channel_id = await _channel(client, owner, "d2")
    item_id = await _item(client, owner, "Длинный пост", LONG_BODY + "\n\n" + RU)
    # No photo yet: a CTA on a caption-overflowing photo post is `blocked`
    # at request time, so the link exists only when the photo comes later.
    pub = await _publication(
        client, owner, item_id, channel_id, cta_text="Подробнее"
    )
    assert pub["cta_text"] == "Подробнее" and pub["status"] == "pending"
    await _photo(client, item_id)

    res = await client.post(
        f"/api/v1/content/publications/{pub['id']}/approve",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 422, res.text
    row = await _row(session_factory, pub["id"])
    assert row.status == "pending" and row.approved_text_hash is None
    async with session_factory() as db:
        link = await db.get(ShareLink, row.cta_share_link_id)
        assert link is not None and link.is_active is True


async def test_qa_d_approve_refused_on_the_translation_text(
    client: httpx.AsyncClient, session_factory
) -> None:
    """The RU item is short, the delivered EN translation is long: the
    check must look at the translation."""
    owner = await _owner(client, "d3")
    channel_id = await _channel(client, owner, "d3")
    item_id = await _item(client, owner, "Короткий пост", "Короткий текст. " + RU)
    translated = await client.post(
        f"/api/v1/content/items/{item_id}/translations",
        json={"language": "en", "title": "Long post", "body_text": LONG_BODY + "\n\n" + EN},
        headers=bearer(owner["token"]),
    )
    assert translated.status_code == 201, translated.text
    translation_id = translated.json()["id"]
    await _photo(client, item_id)
    pub = await _publication(
        client, owner, item_id, channel_id, translation_id=translation_id
    )
    assert pub["status"] == "pending"
    assert "caption limit" in pub["blocked_reason"]

    res = await client.post(
        f"/api/v1/content/publications/{pub['id']}/approve",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 422, res.text
    assert "под фото не доставится" in res.json()["detail"]
    row = await _row(session_factory, pub["id"])
    assert row.status == "pending" and row.approved_text_hash is None


async def test_qa_d_service_call_raises_and_keeps_the_row_clean(
    client: httpx.AsyncClient, session, session_factory
) -> None:
    _, _, pub_id = await _pending_photo_post(client, "d4", LONG_BODY + "\n\n" + RU)
    with pytest.raises(ValueError, match="под фото не доставится"):
        await set_publication_status(session, pub_id, "approved", None)
    # The caller's session is still usable and sees the untouched row.
    row = await session.get(ContentPublication, pub_id)
    await session.refresh(row)
    assert row.status == "pending" and row.approved_text_hash is None
    fresh = await _row(session_factory, pub_id)
    assert fresh.status == "pending" and fresh.approved_text_hash is None


# ---------- E. approval passes ----------


async def test_qa_e_short_text_with_photo_is_approved(
    client: httpx.AsyncClient, session_factory
) -> None:
    owner, _, pub_id = await _pending_photo_post(
        client, "e1", "Короткий текст с припиской. " + RU
    )
    res = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "approved"
    row = await _row(session_factory, pub_id)
    assert row.status == "approved" and row.approved_text_hash


@pytest.mark.parametrize("rights", ["denied", "unknown"])
async def test_qa_e_long_text_approved_once_photo_rights_are_not_confirmed(
    client: httpx.AsyncClient, session_factory, rights: str
) -> None:
    owner, item_id, pub_id = await _pending_photo_post(client, f"e2{rights}", LONG_BODY + "\n\n" + RU)
    assets = await client.get(
        f"/api/v1/media/assets?content_item_id={item_id}", headers=PROTECTED
    )
    media_id = assets.json()[0]["id"]
    patched = await client.patch(
        f"/api/v1/media/{media_id}", json={"rights_status": rights}, headers=PROTECTED
    )
    assert patched.status_code == 200, patched.text

    res = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    assert (await _row(session_factory, pub_id)).status == "approved"


async def test_qa_e_long_text_without_photo_is_approved_and_delivered_as_text(
    client: httpx.AsyncClient, session_factory
) -> None:
    owner = await _owner(client, "e3")
    channel_id = await _channel(client, owner, "e3")
    item_id = await _item(client, owner, "Длинный пост", LONG_BODY + "\n\n" + RU)
    pub = await _publication(client, owner, item_id, channel_id)
    assert pub["blocked_reason"] is None

    res = await client.post(
        f"/api/v1/content/publications/{pub['id']}/approve", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text

    sent: list[str] = []

    class TextBot:
        async def send_message(self, chat_id, text, **kwargs):
            sent.append(text)
            return type("Message", (), {"message_id": 1})()

    outcome = await process_pending_publications(TextBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    assert sent and sent[0].endswith(RU) and len(sent[0]) <= 4096


async def test_qa_e_attribution_at_the_start_of_a_long_text_is_approved(
    client: httpx.AsyncClient, session_factory, monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    owner, item_id, pub_id = await _pending_photo_post(client, "e4", RU + " " + LONG_BODY)
    (tmp_path / f"qa_d049_{item_id}.jpg").write_bytes(b"jpeg")
    res = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text

    captions: list[str] = []

    class PhotoBot:
        async def send_photo(self, chat_id, photo, caption=None, **kwargs):
            captions.append(caption)
            return type("Message", (), {"message_id": 1})()

    outcome = await process_pending_publications(PhotoBot(), session_factory)
    assert outcome == {"delivered": 1, "failed": 0}
    assert captions[0] == ("Длинный пост\n\n" + RU + " " + LONG_BODY)[:TELEGRAM_CAPTION_LIMIT]


# ---------- v2 scope: three refusal cases, boundaries ----------


@pytest.mark.parametrize(
    "units, approved",
    [(1024, True), (1024 + len(RU), False)],
    ids=["attribution-inside-the-window", "attribution-starts-after-the-window"],
)
async def test_qa_g_caption_window_boundary(
    client: httpx.AsyncClient, units: int, approved: bool
) -> None:
    title = "Пост"
    body = "я" * (units - len(title) - 2 - len(RU)) + RU
    assert _size(title, body) == units
    owner, _, pub_id = await _pending_photo_post(client, f"g1{units}", body)
    res = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve", headers=bearer(owner["token"])
    )
    assert (res.status_code == 200) is approved, res.text


@pytest.mark.parametrize(
    "units, approved",
    [(4000, True), (4000 + len(RU), False)],
    ids=["attribution-inside-the-window", "attribution-starts-after-the-window"],
)
async def test_qa_g_message_window_boundary_for_a_text_post(
    client: httpx.AsyncClient, units: int, approved: bool
) -> None:
    title = "Пост"
    body = "я" * (units - len(title) - 2 - len(RU)) + RU
    owner = await _owner(client, f"g2{units}")
    channel_id = await _channel(client, owner, f"g2{units}")
    item_id = await _item(client, owner, title, body)
    pub = await _publication(client, owner, item_id, channel_id)
    res = await client.post(
        f"/api/v1/content/publications/{pub['id']}/approve", headers=bearer(owner["token"])
    )
    assert (res.status_code == 200) is approved, res.text
    if not approved:
        assert "длиннее лимита Telegram" in res.json()["detail"]


async def test_qa_g_approval_refused_when_the_attribution_is_missing(
    client: httpx.AsyncClient, session_factory
) -> None:
    owner = await _owner(client, "g3")
    channel_id = await _channel(client, owner, "g3")
    item_id = await _item(client, owner, "Пост", "Текст без приписки.")
    pub = await _publication(client, owner, item_id, channel_id)
    assert "attribution missing" in pub["blocked_reason"]

    res = await client.post(
        f"/api/v1/content/publications/{pub['id']}/approve", headers=bearer(owner["token"])
    )
    assert res.status_code == 422, res.text
    assert "нет обязательной приписки" in res.json()["detail"]
    row = await _row(session_factory, pub["id"])
    assert row.status == "pending" and row.approved_text_hash is None


async def test_qa_g_approval_refused_for_an_emoji_heavy_photo_post(
    client: httpx.AsyncClient
) -> None:
    """Short in characters (≈570), over the caption limit in UTF-16 units."""
    owner, _, pub_id = await _pending_photo_post(client, "g4", "🌍" * 500 + " " + RU)
    res = await client.post(
        f"/api/v1/content/publications/{pub_id}/approve", headers=bearer(owner["token"])
    )
    assert res.status_code == 422, res.text
    assert "под фото не доставится" in res.json()["detail"]


@pytest.mark.xfail(
    strict=False,
    reason="Accepted design (lead's decision, D-044): the request-time gate "
    "keeps a 500-character reserve per [[MWR]] token, so a deliverable "
    "token post still carries the caption-limit reason (Studio chip, "
    "auto/conditional blocked) although its approval passes",
)
async def test_qa_g_token_post_that_can_be_approved_is_not_flagged(
    client: httpx.AsyncClient
) -> None:
    owner, item_id, channel_id = None, None, None
    owner = await _owner(client, "g5")
    channel_id = await _channel(client, owner, "g5")
    item_id = await _item(client, owner, "Пост", MWR_TOKEN + " " + "Слово " * 150 + RU)
    await _photo(client, item_id)
    pub = await _publication(client, owner, item_id, channel_id)
    approved = await client.post(
        f"/api/v1/content/publications/{pub['id']}/approve", headers=bearer(owner["token"])
    )
    assert approved.status_code == 200, approved.text
    assert "caption limit" not in (pub["blocked_reason"] or "")


async def test_qa_l_text_post_of_about_3000_chars_with_the_attribution_at_the_end_is_approved(
    client: httpx.AsyncClient, session_factory
) -> None:
    owner = await _owner(client, "l1")
    channel_id = await _channel(client, owner, "l1")
    body = ("Абзац текста для чтения. " * 132)[:2942].rstrip() + " " + RU
    assert 2900 < _size("Пост", body) < 3100
    item_id = await _item(client, owner, "Пост", body)
    pub = await _publication(client, owner, item_id, channel_id)
    res = await client.post(
        f"/api/v1/content/publications/{pub['id']}/approve", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    assert (await _row(session_factory, pub["id"])).approved_text_hash


@pytest.mark.parametrize("photo", [True, False], ids=["photo", "text-post"])
async def test_qa_m_refusal_quotes_the_utf16_size_with_the_token_expanded(
    client: httpx.AsyncClient, photo: bool
) -> None:
    title = "Пост"
    if photo:
        body = "🌍" * 500 + " " + MWR_TOKEN + " " + RU
    else:
        # Same shape with the attribution starting after character 4000
        # (delivery cuts text posts at 4000 characters).
        body = "🌍" * 100 + " " + "я" * 4000 + " " + MWR_TOKEN + " " + RU
    # As delivered: every emoji costs 2 units, «[[MWR]]» becomes «MWR Life»,
    # and the text is cut at 4000 characters.
    shown = _utf16(f"{title}\n\n{body.replace(MWR_TOKEN, 'MWR Life')}"[:4000])
    if photo:
        assert shown == 4 + 2 + 1000 + 1 + 8 + 1 + 57
    owner = await _owner(client, f"m{int(photo)}")
    channel_id = await _channel(client, owner, f"m{int(photo)}")
    item_id = await _item(client, owner, title, body)
    if photo:
        await _photo(client, item_id)
    pub = await _publication(client, owner, item_id, channel_id)

    res = await client.post(
        f"/api/v1/content/publications/{pub['id']}/approve", headers=bearer(owner["token"])
    )
    assert res.status_code == 422, res.text
    assert f"({shown} знаков сейчас)" in res.json()["detail"], res.json()["detail"]


# ---------- break attempts ----------


async def test_qa_x_auto_and_conditional_are_blocked_at_request_time(
    client: httpx.AsyncClient
) -> None:
    owner = await _owner(client, "x1")
    channel_id = await _channel(client, owner, "x1")
    item_id = await _item(client, owner, "Длинный пост", LONG_BODY + "\n\n" + RU)
    await _photo(client, item_id)
    for mode in ("auto", "conditional"):
        pub = await _publication(client, owner, item_id, channel_id, mode=mode)
        assert pub["status"] == "blocked", (mode, pub)
        assert "attribution beyond photo caption limit" in pub["blocked_reason"]


async def test_qa_x_photo_added_after_approval_fail_safe_refuses(
    client: httpx.AsyncClient, session_factory
) -> None:
    owner = await _owner(client, "x2")
    channel_id = await _channel(client, owner, "x2")
    item_id = await _item(client, owner, "Длинный пост", LONG_BODY + "\n\n" + RU)
    pub = await _publication(client, owner, item_id, channel_id)
    approved = await client.post(
        f"/api/v1/content/publications/{pub['id']}/approve", headers=bearer(owner["token"])
    )
    assert approved.status_code == 200, approved.text
    await _photo(client, item_id)  # confirmed photo added AFTER the approval

    class NeverBot:
        async def send_photo(self, chat_id, photo, caption=None, **kwargs):  # pragma: no cover
            raise AssertionError("a caption without the attribution must not be sent")

        async def send_media_group(self, chat_id, media, **kwargs):  # pragma: no cover
            raise AssertionError("a caption without the attribution must not be sent")

        async def send_message(self, chat_id, text, **kwargs):  # pragma: no cover
            raise AssertionError("an approved photo post must not go out as plain text")

    outcome = await process_pending_publications(NeverBot(), session_factory)
    assert outcome == {"delivered": 0, "failed": 1}
    row = await _row(session_factory, pub["id"])
    assert row.status == "failed"
    assert "caption window would drop the attribution marker" in row.blocked_reason


async def test_qa_x_cta_line_and_photo_added_after_request(
    client: httpx.AsyncClient, session_factory
) -> None:
    """Round-2 fix: the approval check counts the CTA line exactly as
    delivery does (the body is shortened to leave room for it)."""
    owner = await _owner(client, "x4")
    channel_id = await _channel(client, owner, "x4")
    # Body + attribution fill the whole 1024 window: no room for a CTA line.
    cta = "У" * 110
    filler = "Слово " * 400
    body = filler[: TELEGRAM_CAPTION_LIMIT - len("Длинный пост") - 2 - len(RU) - 1].rstrip() + " " + RU
    assert len("Длинный пост") + 2 + len(body) <= TELEGRAM_CAPTION_LIMIT
    assert _delivery_window_problem("Длинный пост", body, True) is None
    item_id = await _item(client, owner, "Длинный пост", body)
    pub = await _publication(client, owner, item_id, channel_id, cta_text=cta)
    await _photo(client, item_id)  # photo added after the request

    listing = await client.get("/api/v1/content/publications", headers=bearer(owner["token"]))
    listed = [p for p in listing.json()["items"] if p["id"] == pub["id"]][0]
    assert "attribution beyond photo caption limit" in listed["blocked_reason"]

    res = await client.post(
        f"/api/v1/content/publications/{pub['id']}/approve", headers=bearer(owner["token"])
    )
    assert res.status_code == 422, res.text
    assert "под фото не доставится" in res.json()["detail"]
    row = await _row(session_factory, pub["id"])
    assert row.status == "pending" and row.approved_text_hash is None

    # The CTA line is the cause: with the real line the post cannot be
    # delivered, without it the same text can.
    async with session_factory() as db:
        link = await db.get(ShareLink, row.cta_share_link_id)
        suffix = _cta_suffix(cta, link.code)
    assert _delivery_window_problem("Длинный пост", body, True) is None
    assert (
        _delivery_window_problem("Длинный пост", body, True, suffix)
        == "attribution beyond photo caption limit"
    )
    # The quoted size includes the CTA line.
    assert f"({_utf16('Длинный пост') + 2 + _utf16(body) + _utf16(suffix)} знаков сейчас)" in res.json()["detail"]


async def test_qa_x_photo_added_after_request_is_marked_before_approval(
    client: httpx.AsyncClient, session_factory
) -> None:
    """Round-2 fix: the list endpoint recomputes the problem at read time."""
    owner = await _owner(client, "x5")
    channel_id = await _channel(client, owner, "x5")
    item_id = await _item(client, owner, "Длинный пост", LONG_BODY + "\n\n" + RU)
    pub = await _publication(client, owner, item_id, channel_id)
    assert pub["status"] == "pending" and pub["blocked_reason"] is None
    await _photo(client, item_id)

    async def listed() -> dict:
        res = await client.get("/api/v1/content/publications", headers=bearer(owner["token"]))
        assert res.status_code == 200, res.text
        return [p for p in res.json()["items"] if p["id"] == pub["id"]][0]

    current = await listed()
    assert current["status"] == "pending"
    assert "attribution beyond photo caption limit" in current["blocked_reason"]

    # The read-time code is not written back: the stored reason is untouched.
    assert (await _row(session_factory, pub["id"])).blocked_reason is None
    assets = await client.get(f"/api/v1/media/assets?content_item_id={item_id}", headers=PROTECTED)
    patched = await client.patch(
        f"/api/v1/media/{assets.json()[0]['id']}",
        json={"rights_status": "denied"},
        headers=PROTECTED,
    )
    assert patched.status_code == 200, patched.text
    assert (await listed())["blocked_reason"] is None


# ---------- round 2: list endpoint, CTA line, approval mirrors delivery ----------


async def _listed(client: httpx.AsyncClient, owner: dict, publication_id: int) -> dict:
    res = await client.get("/api/v1/content/publications", headers=bearer(owner["token"]))
    assert res.status_code == 200, res.text
    return [p for p in res.json()["items"] if p["id"] == publication_id][0]


async def test_qa_r_list_marks_only_pending_undeliverable_rows(
    client: httpx.AsyncClient, session_factory
) -> None:
    code = "attribution beyond photo caption limit"
    owner = await _owner(client, "r1")
    channel_id = await _channel(client, owner, "r1")

    # a. pending, photo present at the request time: the request-time reason.
    item = await _item(client, owner, "Пост", LONG_BODY + "\n\n" + RU)
    await _photo(client, item)
    at_request = await _publication(client, owner, item, channel_id)
    reason = (await _listed(client, owner, at_request["id"]))["blocked_reason"]
    assert reason.count(code) == 1, reason

    # b. pending and deliverable: nothing is added.
    item = await _item(client, owner, "Пост", "Короткий текст. " + RU)
    await _photo(client, item)
    fine = await _publication(client, owner, item, channel_id)
    assert (await _listed(client, owner, fine["id"]))["blocked_reason"] is None

    # c. pending text post beyond the message window (no request-time reason).
    item = await _item(client, owner, "Пост", "Абзац текста. " * 600 + "\n\n" + RU)
    long_text = await _publication(client, owner, item, channel_id)
    assert long_text["blocked_reason"] is None
    listed = await _listed(client, owner, long_text["id"])
    assert "text beyond message window" in listed["blocked_reason"]

    # d. blocked (auto) row: its stored reason, the code is not appended twice.
    item = await _item(client, owner, "Пост", LONG_BODY + "\n\n" + RU)
    await _photo(client, item)
    blocked = await _publication(client, owner, item, channel_id, mode="auto")
    assert blocked["status"] == "blocked"
    listed = await _listed(client, owner, blocked["id"])
    assert listed["blocked_reason"] == blocked["blocked_reason"]
    assert listed["blocked_reason"].count(code) == 1

    # e. approved row: nothing is added.
    item = await _item(client, owner, "Пост", "Короткий текст. " + RU)
    await _photo(client, item)
    approved = await _publication(client, owner, item, channel_id)
    res = await client.post(
        f"/api/v1/content/publications/{approved['id']}/approve",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 200, res.text
    assert (await _listed(client, owner, approved["id"]))["blocked_reason"] is None

    # f. failed row: the delivery error only.
    item = await _item(client, owner, "Пост", "Короткий текст. " + RU)
    await _photo(client, item)
    failed = await _publication(client, owner, item, channel_id)
    res = await client.post(
        f"/api/v1/content/publications/{failed['id']}/approve",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 200, res.text
    outcome = await process_pending_publications(
        type("Bot", (), {})(), session_factory, publication_id=failed["id"]
    )
    assert outcome == {"delivered": 0, "failed": 1}  # the photo file does not exist
    listed = await _listed(client, owner, failed["id"])
    assert listed["status"] == "failed"
    assert code not in (listed["blocked_reason"] or "")
    assert (await _row(session_factory, failed["id"])).blocked_reason == listed["blocked_reason"]


async def test_qa_r_list_uses_the_translation_text(client: httpx.AsyncClient) -> None:
    owner = await _owner(client, "r2")
    channel_id = await _channel(client, owner, "r2")
    item_id = await _item(client, owner, "Пост", "Короткий текст. " + RU)
    translated = await client.post(
        f"/api/v1/content/items/{item_id}/translations",
        json={"language": "en", "title": "Long post", "body_text": LONG_BODY + "\n\n" + EN},
        headers=bearer(owner["token"]),
    )
    assert translated.status_code == 201, translated.text
    await _photo(client, item_id)

    item_language = await _publication(client, owner, item_id, channel_id)
    translation = await _publication(
        client, owner, item_id, channel_id, translation_id=translated.json()["id"]
    )
    assert (await _listed(client, owner, item_language["id"]))["blocked_reason"] is None
    listed = await _listed(client, owner, translation["id"])
    assert "attribution beyond photo caption limit" in listed["blocked_reason"]


async def test_qa_r_inactive_cta_link_is_not_counted(
    client: httpx.AsyncClient, session_factory, monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    owner = await _owner(client, "r3")
    channel_id = await _channel(client, owner, "r3")
    cta = "У" * 110
    body = (
        ("Слово " * 400)[: TELEGRAM_CAPTION_LIMIT - len("Пост") - 2 - len(RU) - 1].rstrip()
        + " " + RU
    )
    item_id = await _item(client, owner, "Пост", body)
    pub = await _publication(client, owner, item_id, channel_id, cta_text=cta)
    await _photo(client, item_id)
    (tmp_path / f"qa_d049_{item_id}.jpg").write_bytes(b"jpeg")
    url = f"/api/v1/content/publications/{pub['id']}/approve"

    # Active link: the CTA line leaves no room for the attribution.
    listed = await _listed(client, owner, pub["id"])
    assert "attribution beyond photo caption limit" in listed["blocked_reason"]
    refused = await client.post(url, headers=bearer(owner["token"]))
    assert refused.status_code == 422, refused.text

    async with session_factory() as db:
        row = await db.get(ContentPublication, pub["id"])
        link = await db.get(ShareLink, row.cta_share_link_id)
        link.is_active = False
        await db.commit()

    # Inactive link: delivery appends no CTA line, so the post is deliverable.
    assert (await _listed(client, owner, pub["id"]))["blocked_reason"] is None
    approved = await client.post(url, headers=bearer(owner["token"]))
    assert approved.status_code == 200, approved.text

    captions: list[str] = []

    class PhotoBot:
        async def send_photo(self, chat_id, photo, caption=None, **kwargs):
            captions.append(caption)
            return type("Message", (), {"message_id": 1})()

    outcome = await process_pending_publications(PhotoBot(), session_factory)
    assert outcome["delivered"] == 1
    assert captions[0] == f"Пост\n\n{body}"


class _TelegramLikeBot:
    """Accepts what Telegram accepts; anything else is a delivery error."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def _check(self, text: str, limit: int) -> None:
        if not any(m in text.lower() for m in ATTRIBUTION_MARKERS):
            raise RuntimeError("attribution missing in what was sent")
        if _utf16(text) > limit:
            raise RuntimeError("message is too long")

    async def send_photo(self, chat_id, photo, caption=None, **kwargs):
        self._check(caption, TELEGRAM_CAPTION_LIMIT)
        self.sent.append(caption)
        return type("Message", (), {"message_id": 1})()

    async def send_message(self, chat_id, text, **kwargs):
        self._check(text, 4096)
        self.sent.append(text)
        return type("Message", (), {"message_id": 1})()


def _filler(units: int, title: str = "Пост") -> str:
    """A body of plain characters with the attribution at the end, the
    whole post measuring ``units`` UTF-16 units."""
    return "я" * (units - len(title) - 2 - len(RU)) + RU


_LONG_CTA = "У" * 110
_CASES = [
    ("long-text-photo", LONG_BODY + "\n\n" + RU, True, None, False),
    ("long-text-no-photo", LONG_BODY + "\n\n" + RU, False, None, True),
    ("emoji-over-caption-window", "🌍" * 500 + " " + RU, True, None, False),
    ("emoji-exactly-1024-units", "🌍" * 480 + " " + RU, True, None, True),
    ("text-attribution-beyond-4000", "Абзац текста. " * 600 + "\n\n" + RU, False, None, False),
    ("text-attribution-first", RU + " " + "Абзац текста. " * 600, False, None, True),
    ("full-window-plus-cta", _filler(1024), True, _LONG_CTA, False),
    ("room-left-for-cta", _filler(1024 - len(_cta_suffix(_LONG_CTA, "x" * 10))), True, _LONG_CTA, True),
    ("token-post", MWR_TOKEN + " " + "Слово " * 150 + RU, True, None, True),
    ("attribution-missing", LONG_BODY, True, None, False),
    ("text-plus-cta", "Абзац текста. " * 600 + "\n\n" + RU, False, _LONG_CTA, False),
    # 4061 UTF-16 units, but the attribution is inside the 4000-character
    # cut delivery makes: Telegram accepts it, so must the approval.
    ("emoji-text-post-4061-units", "🌍" * 1994 + " " + MWR_TOKEN + " " + RU, False, None, True),
    ("emoji-text-post-over-4096-units", "🌍" * 2100 + " " + RU + " " + "я" * 100, False, None, False),
]


@pytest.mark.parametrize("name, body, photo, cta, approved", _CASES)
async def test_qa_r_approval_decision_mirrors_delivery(
    client: httpx.AsyncClient, session_factory, monkeypatch, tmp_path,
    name: str, body: str, photo: bool, cta, approved: bool,
) -> None:
    """Whatever the approval decides must be what Telegram does: an
    approved post is sent with its attribution inside the window, a
    refused one can never be sent."""
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    owner = await _owner(client, "r4")
    channel_id = await _channel(client, owner, "r4")
    item_id = await _item(client, owner, "Пост", body)
    late_photo = name == "full-window-plus-cta"
    # With photo AND CTA present at the request time the request-time gate
    # blocks the row (nothing to approve), so here the photo comes later.
    if photo and not late_photo:
        await _photo(client, item_id)
        (tmp_path / f"qa_d049_{item_id}.jpg").write_bytes(b"jpeg")
    pub = await _publication(client, owner, item_id, channel_id, cta_text=cta)
    assert pub["status"] == "pending", (name, pub["status"])
    if photo and late_photo:
        await _photo(client, item_id)
        (tmp_path / f"qa_d049_{item_id}.jpg").write_bytes(b"jpeg")
    res = await client.post(
        f"/api/v1/content/publications/{pub['id']}/approve", headers=bearer(owner["token"])
    )
    assert (res.status_code == 200) is approved, (name, res.status_code, res.text)
    if not approved:
        assert res.status_code == 422
        assert res.json()["detail"]  # a Russian explanation
        # Bypass the approval (as an approval given before D-049 would be).
        async with session_factory() as db:
            row = await db.get(ContentPublication, pub["id"])
            row.status = "approved"
            row.approved_text_hash = _snapshot_hash(
                await db.get(ContentItem, row.content_item_id), None, row
            )
            await db.commit()

    bot = _TelegramLikeBot()
    outcome = await process_pending_publications(bot, session_factory)
    row = await _row(session_factory, pub["id"])
    if approved:
        assert outcome == {"delivered": 1, "failed": 0}, (name, row.blocked_reason)
        assert len(bot.sent) == 1
        assert RU in bot.sent[0] or EN in bot.sent[0]
        if cta:
            assert f"\n\n{cta}: https://t.me/" in bot.sent[0]
    else:
        assert outcome == {"delivered": 0, "failed": 1}, (name, bot.sent)
        assert bot.sent == []
        assert row.status == "failed"


