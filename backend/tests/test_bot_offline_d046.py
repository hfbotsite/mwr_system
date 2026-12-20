"""Bot-offline and re-queue compliance regressions (D-046, D-045 / D-047).

Part of the product suite: nothing here skips, depends on test order or
reaches the network.

Why this module exists
----------------------
The repository-root ``.env`` on the dev stand carries the LIVE Telegram bot
token and ``Settings`` reads it (``env_file=(".env", "../.env")``), so an
ordinary pytest run starts with a real token in the cached settings. The
autouse ``bot_offline`` fixture (``conftest.py``) blanks it for every test;
this module guards that guard:

* inside a test ``get_settings().bot_token`` is empty;
* a test that needs a token still gets its own fake one — set in the body
  or from its own (non-autouse) fixture;
* with the empty token the three production paths that would otherwise
  build a REAL aiogram ``Bot`` refuse to work: ``/deliver`` → 503, the
  acquisition summary reports ``telegram_available=false``, Mini App auth
  → 503 — and not a single DNS lookup is attempted;
* the public bot username default and the example env file (D-046:
  ``wti_travel_bot`` serves both channels);
* deep links follow the configured ``bot_username`` (share-link URL, CTA
  reserve, delivered CTA line).

The second half is the regression net for the re-queue rule (D-045 /
D-047, bypass found by the D-046 QA gate; reworked by D-048): a
publication's translation stays editable while the row is ``failed`` or
``published``, so a re-queue (``/resend``) must never carry text other
than the approved one. (``/retry`` was removed by D-050: a failed post is
deleted and created anew.)

* The row has an approved-text snapshot (D-048): unchanged text → allowed
  without a gate re-run; ANY edit → 422 «changed after approval».
* The row has no snapshot (approved before D-048): the hard compliance
  gates (income claims / attribution) judge the CURRENT text (D-047).

The ``NON_COMPLIANT_EDITS`` cases run against the hash rule; the same
edits against a legacy row are ``test_d048_legacy_row_falls_back_to_the_
hard_gates``.

Every assertion is made on a boolean computed OUTSIDE the ``assert``:
pytest prints operand values on failure, and one of them may be a secret.
"""

import hashlib
import socket
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, func, select

import app.services.content as content_service
from app.core.config import Settings, get_settings
from app.core.db import get_session_factory
from app.main import app
from app.models.content import ContentItem, ContentPublication
from app.models.content import ContentTranslation, PublishingChannel
from app.models.marketing import ShareLink
from app.services.content import (
    TEXT_CHANGED_REASON,
    _cta_suffix_reserve,
    approved_text_hash,
    process_pending_publications,
    request_publication,
    set_publication_status,
)
from app.services.links import CODE_LENGTH

from conftest import PROTECTED
from tests.test_content_pipeline import FakeMessage, make_channel, make_item

FAKE_TOKEN = "7000000001:fake-token-set-in-the-body"
FIXTURE_FAKE_TOKEN = "7000000001:fake-token-set-by-a-fixture"
DEFAULT_BOT_USERNAME = "wti_travel_bot"
# A configured name whose length differs from the real bot's.
PROBE_USERNAME = "qa_probe_bot_with_a_much_longer_name"


def _token_is_blank() -> bool:
    """Computed outside the assert on purpose (see the module docstring)."""
    return get_settings().bot_token == ""


# --- The token is neutralised for every test ---------------------------------


def test_token_is_blank_inside_a_test() -> None:
    """The autouse ``bot_offline`` fixture neutralises the .env token."""
    blank = _token_is_blank()
    assert blank, "get_settings().bot_token is NOT blank inside a test"


async def test_own_fake_token_in_the_body_wins(monkeypatch) -> None:
    blank_before = _token_is_blank()
    assert blank_before, "token must be blank when the test body starts"
    monkeypatch.setattr(get_settings(), "bot_token", FAKE_TOKEN)
    seen = get_settings().bot_token == FAKE_TOKEN
    assert seen, "a test's own fake token must win over the autouse fixture"


@pytest.fixture
def own_fake_token(monkeypatch):
    """A test module's NON-autouse fixture that sets its own fake token."""
    monkeypatch.setattr(get_settings(), "bot_token", FIXTURE_FAKE_TOKEN)


async def test_own_fixture_token_wins_over_the_autouse_blank(
    own_fake_token,
) -> None:
    """Fixture ordering: ``bot_offline`` (autouse) must run BEFORE a test's
    own token fixture, never after it."""
    seen = get_settings().bot_token == FIXTURE_FAKE_TOKEN
    assert seen, "autouse bot_offline ran AFTER the test's own token fixture"


# --- With the empty token no real Bot path works -----------------------------


@pytest.fixture
def no_network(monkeypatch) -> list[str]:
    """Per-test DNS tripwire: an outbound request by host name fails here
    instead of leaving the machine. Returns the attempted host names."""
    attempted: list[str] = []

    def _blocked(host, *args, **kwargs):
        attempted.append(str(host))
        raise RuntimeError("network access blocked by the test")

    monkeypatch.setattr(socket, "getaddrinfo", _blocked)
    monkeypatch.setattr(socket, "gethostbyname", _blocked)
    return attempted


async def test_deliver_endpoint_refuses_without_token(
    client, no_network
) -> None:
    """POST /content/publications/{id}/deliver builds a REAL aiogram Bot
    from get_settings().bot_token. Under pytest it must refuse: 503, and
    not a single outbound lookup."""
    channel_id = await _channel(client, "tg_bo_deliver")
    item_id = await _item(client, "deliver", "Текст независимого дистрибьютора.")
    publication = await _publish(client, item_id, channel_id, mode="manual_review")
    created = publication.status_code == 201
    assert created, f"publication: HTTP {publication.status_code}"
    publication_id = publication.json()["id"]
    approved = await client.post(
        f"/api/v1/content/publications/{publication_id}/approve",
        headers=PROTECTED,
    )
    approved_ok = approved.status_code == 200
    assert approved_ok, f"approve: HTTP {approved.status_code}"

    blank_before = _token_is_blank()
    res = await client.post(
        f"/api/v1/content/publications/{publication_id}/deliver",
        headers=PROTECTED,
    )
    blank_after = _token_is_blank()
    assert blank_before, "token must be blank before the deliver call"
    assert blank_after, "token must be blank after the deliver call"
    refused = res.status_code == 503
    refused_msg = f"deliver must refuse without a token, got HTTP {res.status_code}"
    assert refused, refused_msg
    no_lookups = no_network == []
    assert no_lookups, f"outbound DNS lookups attempted: {no_network}"


async def test_acquisition_reports_telegram_unavailable(
    client, session, no_network
) -> None:
    """With a token the summary calls getChatMemberCount for every active
    channel; without one it must report telegram_available=false and make
    no lookup."""
    session.add(
        PublishingChannel(
            code="wti_bot_offline",
            kind="telegram",
            chat_id="@wti_bot_offline",
            language="ru",
            is_active=True,
        )
    )
    await session.commit()

    blank = _token_is_blank()
    res = await client.get("/api/v1/analytics/acquisition", headers=PROTECTED)
    assert blank, "token must be blank during the acquisition call"
    ok = res.status_code == 200
    assert ok, f"acquisition: HTTP {res.status_code}"
    body = res.json()
    unavailable = body["telegram_available"] is False
    assert unavailable, "acquisition must report telegram_available=false under pytest"
    no_counts = all(c["subscribers"] is None for c in body["channels"])
    assert no_counts, "no subscriber count may be fetched under pytest"
    no_lookups = no_network == []
    assert no_lookups, f"outbound DNS lookups attempted: {no_network}"


async def test_miniapp_auth_disabled_without_token(client) -> None:
    """A non-empty token would move the endpoint from 503 (auth off) to
    signature verification; under pytest it must stay off."""
    res = await client.post(
        "/api/v1/miniapp/auth",
        json={"init_data": "user=%7B%7D&auth_date=1&hash=00"},
    )
    blank = _token_is_blank()
    assert blank, "token must be blank during the miniapp call"
    disabled = res.status_code == 503
    assert disabled, f"miniapp auth must be off without a token, got HTTP {res.status_code}"


# --- Bot username (D-046) ----------------------------------------------------


def test_default_bot_username_without_env_var_and_env_file(monkeypatch) -> None:
    monkeypatch.delenv("BOT_USERNAME", raising=False)
    is_default = Settings(_env_file=None).bot_username == DEFAULT_BOT_USERNAME
    assert is_default, "Settings default bot_username is not the D-046 bot"
    monkeypatch.setenv("BOT_USERNAME", "qa_probe_override_bot")
    overridden = (
        Settings(_env_file=None).bot_username == "qa_probe_override_bot"
    )
    assert overridden, "BOT_USERNAME env var is not picked up by Settings"


def test_env_example_carries_the_bot_settings_without_a_token() -> None:
    example = Path(__file__).resolve().parents[2] / ".env.example"
    is_example = example.name == ".env.example"  # guard: never the private .env
    assert is_example, "this test must read .env.example only"
    lines = example.read_text(encoding="utf-8").splitlines()
    usernames = [
        line.split("=", 1)[1].strip()
        for line in lines
        if line.startswith("BOT_USERNAME=")
    ]
    tokens = [
        line.split("=", 1)[1].strip()
        for line in lines
        if line.startswith("BOT_TOKEN=")
    ]
    username_ok = usernames == [DEFAULT_BOT_USERNAME]
    assert username_ok, ".env.example must list BOT_USERNAME=wti_travel_bot once"
    example_token_empty = tokens == [""]
    assert example_token_empty, ".env.example must NOT carry a BOT_TOKEN value"


async def test_share_link_urls_follow_the_configured_username(
    client, monkeypatch
) -> None:
    """URLs are derived from the setting at read time: a link created
    under one name is reported under whatever name is configured now."""
    payload = {"source": "instagram", "referrer_type": "system"}
    original = get_settings().bot_username
    names_differ = PROBE_USERNAME != original
    assert names_differ, "probe name must differ from the real one"

    first = (
        await client.post("/api/v1/links", json=payload, headers=PROTECTED)
    ).json()
    follows_original = first["url"] == (
        f"https://t.me/{original}?start={first['code']}"
    )
    assert follows_original, "share-link URL does not use the configured name"

    monkeypatch.setattr(get_settings(), "bot_username", PROBE_USERNAME)
    second = (
        await client.post("/api/v1/links", json=payload, headers=PROTECTED)
    ).json()
    follows_probe = second["url"] == (
        f"https://t.me/{PROBE_USERNAME}?start={second['code']}"
    )
    assert follows_probe, "share-link URL must follow the configured name"

    listed = {
        row["id"]: row["url"]
        for row in (await client.get("/api/v1/links", headers=PROTECTED)).json()
    }
    old_link_renamed = listed[first["id"]].startswith(
        f"https://t.me/{PROBE_USERNAME}?start="
    )
    assert old_link_renamed, "existing links must be reported with the new name"


def test_cta_reserve_follows_the_configured_username(monkeypatch) -> None:
    """The caption reserve for the CTA line must grow/shrink with the
    configured name — otherwise a longer name could cut the link."""
    original = get_settings().bot_username
    baseline = _cta_suffix_reserve(5)
    monkeypatch.setattr(get_settings(), "bot_username", PROBE_USERNAME)
    patched = _cta_suffix_reserve(5)
    expected = (
        2 + 5 + 2 + len(f"https://t.me/{PROBE_USERNAME}?start=") + CODE_LENGTH
    )
    exact = patched == expected
    assert exact, "CTA reserve must be computed from the configured name"
    delta_ok = patched - baseline == len(PROBE_USERNAME) - len(original)
    assert delta_ok, "CTA reserve must change with the length of the name"


async def test_delivered_cta_line_follows_the_configured_username(
    session, session_factory, monkeypatch
) -> None:
    """The CTA line appended to a delivered post uses the configured name."""
    monkeypatch.setattr(get_settings(), "bot_username", PROBE_USERNAME)
    channel = await make_channel(session, code="tg_bo_cta", chat_id="@qa_bo_cta")
    item = await make_item(session, external_url="https://example.com/bo-cta")
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None, cta_text="Подробнее"
    )
    outcome, posted = await _deliver(session_factory, publication.id)
    delivered = outcome == {"delivered": 1, "failed": 0}
    assert delivered, f"delivery outcome: {outcome}"
    link = (
        await session.execute(
            select(ShareLink).where(ShareLink.id == publication.cta_share_link_id)
        )
    ).scalar_one()
    expected_tail = f"Подробнее: https://t.me/{PROBE_USERNAME}?start={link.code}"
    tail_ok = bool(posted) and posted[0].endswith(expected_tail)
    assert tail_ok, "delivered CTA line does not use the configured bot username"


# --- Re-queue paths never carry text other than the approved one -----------
# D-045 / D-047 / D-048. While a publication is failed or published its
# translation stays editable (the freeze covers pending/approved only). The
# rows built by ``_translation_publication`` carry an approved-text snapshot,
# so the cases below are refused by the D-048 hash rule; the same edits
# against a legacy row (no snapshot) are in
# ``test_d048_legacy_row_falls_back_to_the_hard_gates``.

ATTRIBUTION = "независимым дистрибьютором"
INCOME_CLAIM = "Гарантированный доход без усилий."
CLEAN_TEXT = (
    "Красивые направления и отели к отпуску. "
    "Материал подготовлен независимым дистрибьютором."
)
# 30 x 41 chars: the attribution marker starts beyond char 1024.
LONG_TEXT = "Красивые направления и отели к отпуску. " * 30 + " " + ATTRIBUTION

NON_COMPLIANT_EDITS = [
    pytest.param("Title", INCOME_CLAIM + " " + ATTRIBUTION, id="body_claim"),
    pytest.param(INCOME_CLAIM, CLEAN_TEXT, id="title_only_claim"),
    pytest.param(
        "Title", "ГАРАНТИРОВАННЫЙ ДОХОД. " + ATTRIBUTION, id="uppercase_claim"
    ),
    pytest.param(
        "Title",
        "Guaranteed income for everyone. Independent Distributor",
        id="english_claim",
    ),
    pytest.param(
        "Title", "Красивые направления и отели к отпуску. Просто текст.",
        id="attribution_missing",
    ),
]


class _FailingBot:
    """Stands in for the Telegram bot: every send fails (network error)."""

    async def send_message(self, chat_id, text, entities=None, **kwargs):
        raise RuntimeError("telegram unreachable")


class _RecordingBot:
    """Stands in for the Telegram bot: records what would be posted."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    async def send_message(self, chat_id, text, entities=None, **kwargs):
        self.texts.append(text)
        return FakeMessage()

    async def send_photo(self, chat_id, photo, caption=None, **kwargs):
        self.texts.append(caption or "")
        return FakeMessage()


async def _channel(client: httpx.AsyncClient, code: str) -> int:
    res = await client.post(
        "/api/v1/content/channels",
        json={"code": code, "chat_id": "@qa_" + code, "language": "ru"},
        headers=PROTECTED,
    )
    created = res.status_code == 201
    assert created, f"channel: HTTP {res.status_code}"
    return res.json()["id"]


async def _item(client: httpx.AsyncClient, tag: str, body: str = CLEAN_TEXT) -> int:
    res = await client.post(
        "/api/v1/content/items",
        json={
            "title": "Заголовок",
            "body_text": body,
            "language": "ru",
            "external_url": f"https://example.com/qa-bot-offline-{tag}",
        },
        headers=PROTECTED,
    )
    created = res.status_code == 201
    assert created, f"item: HTTP {res.status_code}"
    return res.json()["id"]


def _translations_url(item_id: int) -> str:
    return f"/api/v1/content/items/{item_id}/translations"


async def _add_translation(
    client: httpx.AsyncClient, item_id: int, title: str, body: str
) -> int:
    """Create/overwrite the EN translation; returns the HTTP status."""
    res = await client.post(
        _translations_url(item_id),
        json={"language": "en", "title": title, "body_text": body},
        headers=PROTECTED,
    )
    return res.status_code


async def _translation_id(client: httpx.AsyncClient, item_id: int, tag: str) -> int:
    res = await client.post(
        _translations_url(item_id),
        json={"language": "en", "title": "Title " + tag, "body_text": CLEAN_TEXT},
        headers=PROTECTED,
    )
    created = res.status_code == 201
    assert created, f"translation: HTTP {res.status_code}"
    return res.json()["id"]


async def _publish(
    client: httpx.AsyncClient,
    item_id: int,
    channel_id: int,
    translation_id: int | None = None,
    mode: str = "auto",
    cta_text: str | None = None,
) -> httpx.Response:
    payload = {"content_item_id": item_id, "channel_id": channel_id, "mode": mode}
    if translation_id is not None:
        payload["translation_id"] = translation_id
    if cta_text is not None:
        payload["cta_text"] = cta_text
    return await client.post(
        "/api/v1/content/publications", json=payload, headers=PROTECTED
    )


async def _translation_publication(
    client: httpx.AsyncClient, tag: str
) -> tuple[int, int]:
    """Item + EN translation + auto publication on a fresh channel."""
    channel_id = await _channel(client, "tg_bo_" + tag)
    item_id = await _item(client, tag)
    translation_id = await _translation_id(client, item_id, tag)
    publication = await _publish(client, item_id, channel_id, translation_id)
    published_ok = publication.status_code == 201
    assert published_ok, f"publication: HTTP {publication.status_code}"
    return item_id, publication.json()["id"]


async def _fail_delivery(session_factory, publication_id: int) -> None:
    """The real delivery loop with a bot whose sends fail → ``failed``."""
    await process_pending_publications(
        _FailingBot(), session_factory, publication_id=publication_id
    )


async def _deliver(session_factory, publication_id: int) -> tuple[dict, list[str]]:
    """The real delivery loop with a recording bot: (outcome, posted texts)."""
    bot = _RecordingBot()
    outcome = await process_pending_publications(
        bot, session_factory, publication_id=publication_id
    )
    return outcome, bot.texts


async def _status(session, publication_id: int) -> str:
    """Fresh read (column query — never a cached ORM instance)."""
    return (
        await session.execute(
            select(ContentPublication.status).where(
                ContentPublication.id == publication_id
            )
        )
    ).scalar_one()


async def _publication_count(session, item_id: int) -> int:
    return (
        await session.execute(
            select(func.count())
            .select_from(ContentPublication)
            .where(ContentPublication.content_item_id == item_id)
        )
    ).scalar_one()


def _mentions(res: httpx.Response, needle: str) -> bool:
    try:
        detail = res.json().get("detail")
    except ValueError:
        return False
    return isinstance(detail, str) and needle in detail


@pytest.mark.parametrize(("title", "body"), NON_COMPLIANT_EDITS)
async def test_resend_refuses_non_compliant_edit(
    client, session, session_factory, title, body
) -> None:
    """After delivery the translation is editable again: a resend must
    refuse text that differs from the approved one and create no clone."""
    item_id, publication_id = await _translation_publication(client, "resend")
    await _deliver(session_factory, publication_id)
    published = await _status(session, publication_id) == "published"
    assert published, "precondition: the publication must be delivered"
    before = await _publication_count(session, item_id)
    edit = await _add_translation(client, item_id, title, body)
    edited = edit == 201
    assert edited, f"precondition: edit after delivery must pass, got HTTP {edit}"

    res = await client.post(
        f"/api/v1/content/publications/{publication_id}/resend", headers=PROTECTED
    )
    refused = res.status_code == 422
    assert refused, f"resend must refuse text failing the hard gates, got HTTP {res.status_code}"
    named = _mentions(res, "changed after approval")
    assert named, "a row with a snapshot is refused by the hash rule"
    no_clone = await _publication_count(session, item_id) == before
    assert no_clone, "a refused resend must not create a clone"


async def test_resend_gates_the_item_text_of_item_publications(
    client, session, session_factory
) -> None:
    """A publication without a translation delivers the ITEM text. No API
    route edits an item (pinned below), so the edit is made in the DB
    here: the resend must still refuse text that differs from the
    approved one."""
    channel_id = await _channel(client, "tg_bo_item_resend")
    item_id = await _item(client, "item_resend")
    publication = await _publish(client, item_id, channel_id)
    publication_id = publication.json()["id"]
    await _deliver(session_factory, publication_id)
    ready = await _status(session, publication_id) == "published"
    assert ready, "precondition: the publication must be published"
    row = await session.get(ContentItem, item_id)
    row.body_text = INCOME_CLAIM + " " + ATTRIBUTION
    await session.commit()

    res = await _requeue(client, publication_id, "resend")
    refused = res.status_code == 422
    assert refused, f"resend must refuse the edited item text, got HTTP {res.status_code}"


async def test_item_text_has_no_edit_route_and_a_used_item_is_deletable(
    client, session
) -> None:
    """Item publications are safe only because nothing can change the item
    text after creation. D-050: a material WITH publications is deletable —
    the delete erases the publications together with the material."""
    item_id = await _item(client, "immutable")
    for method in ("patch", "put", "post"):
        res = await getattr(client, method)(
            f"/api/v1/content/items/{item_id}",
            json={"title": "x", "body_text": INCOME_CLAIM},
            headers=PROTECTED,
        )
        closed = res.status_code in (404, 405)
        assert closed, f"{method.upper()} must not edit an item, got HTTP {res.status_code}"
    shown = await client.get(f"/api/v1/content/items/{item_id}", headers=PROTECTED)
    unchanged = shown.json()["body_text"] == CLEAN_TEXT
    assert unchanged, "item text changed"

    channel_id = await _channel(client, "tg_bo_immutable")
    publication_id = (await _publish(client, item_id, channel_id)).json()["id"]
    res = await client.delete(f"/api/v1/content/items/{item_id}", headers=PROTECTED)
    deleted = res.status_code == 200
    assert deleted, f"a used item must be deletable (D-050), got HTTP {res.status_code}"
    assert res.json()["publication_ids"] == [publication_id]
    listing = await client.get("/api/v1/content/items", headers=PROTECTED)
    erased = item_id not in [row["id"] for row in listing.json()["items"]]
    assert erased, "the item must be gone"


async def _detach_translation(session, translation_id: int, publication_id: int) -> None:
    """FK ``translation_id`` is ON DELETE SET NULL (PostgreSQL): emulate the
    row-level effect of the translation disappearing."""
    await session.execute(
        delete(ContentTranslation).where(ContentTranslation.id == translation_id)
    )
    row = await session.get(ContentPublication, publication_id)
    row.translation_id = None
    await session.commit()


# --- D-048: approved-text snapshot -------------------------------------------
# The approval covers ONE text: its SHA-256 is stored when the row becomes
# approved; a re-queue (resend) and the delivery itself refuse any
# other text. Rows approved before the snapshot existed (NULL) fall back to
# the hard gates (D-047).

ITEM_TITLE = "Заголовок"
CTA_LINE = "Подробнее"
ADDED_SENTENCE = " Ещё одно предложение про сезон."
CLAIMS_TEXT = INCOME_CLAIM + " " + ATTRIBUTION  # a human-approved income claim


def _expected_hash(title: str, body: str, cta_text: str | None = None) -> str:
    """Independent recomputation (the service helper is NOT used here)."""
    payload = f"{title}\n\n{body}"
    if cta_text:
        payload += f"\n\n{cta_text}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def _column(session, publication_id: int, column) -> object:
    """Fresh column read — never a cached ORM instance."""
    return (
        await session.execute(
            select(column).where(ContentPublication.id == publication_id)
        )
    ).scalar_one()


async def _hash_of(session, publication_id: int) -> str | None:
    return await _column(
        session, publication_id, ContentPublication.approved_text_hash
    )


async def _blocked_reason(session, publication_id: int) -> str | None:
    return await _column(session, publication_id, ContentPublication.blocked_reason)


async def _requeue(client: httpx.AsyncClient, publication_id: int, path: str):
    return await client.post(
        f"/api/v1/content/publications/{publication_id}/{path}", headers=PROTECTED
    )


def _forbid_gate_rerun(monkeypatch) -> None:
    """Tripwire: with a matching snapshot the compliance gates must NOT run."""

    async def _unexpected(*args, **kwargs):
        raise AssertionError("compliance gates were re-run on a snapshot match")

    monkeypatch.setattr(content_service, "run_gates", _unexpected)


def _outcome_is(outcome: dict, **expected: int) -> bool:
    """Exact shape check: the loop returns {'delivered': n, 'failed': n}."""
    return outcome == {"delivered": expected["delivered"], "failed": expected["failed"]}


class _RaisingBot:
    """Stands in for the Telegram bot: any send attempt fails the test."""

    async def send_message(self, chat_id, text, entities=None, **kwargs):
        raise AssertionError("a send was attempted")

    async def send_photo(self, chat_id, photo, caption=None, **kwargs):
        raise AssertionError("a send was attempted")

    async def send_media_group(self, chat_id, media, **kwargs):
        raise AssertionError("a send was attempted")


@pytest.mark.parametrize(
    ("mode", "body", "status", "has_hash"),
    [
        pytest.param("auto", CLEAN_TEXT, "approved", True, id="auto_clean"),
        pytest.param("conditional", CLEAN_TEXT, "pending", False, id="conditional"),
        pytest.param("manual_review", CLAIMS_TEXT, "pending", False, id="manual_review"),
        pytest.param("auto", CLAIMS_TEXT, "blocked", False, id="auto_blocked"),
    ],
)
async def test_d048_hash_is_set_exactly_when_a_row_becomes_approved(
    session, mode, body, status, has_hash
) -> None:
    """A: only an approval stores the hash — a pending or blocked row has
    none; an auto-approved row stores SHA-256(title + blank line + body)."""
    channel = await make_channel(session, code=f"tg_d048_a_{mode}", chat_id="@d048_a")
    item = await make_item(session, title=ITEM_TITLE, body=body)
    publication = await request_publication(
        session, item.id, None, channel.id, mode, None
    )
    in_status = publication.status == status
    assert in_status, f"expected {status}, got {publication.status}"
    stored = await _hash_of(session, publication.id)
    snapshot_ok = (
        stored == _expected_hash(ITEM_TITLE, body) if has_hash else stored is None
    )
    assert snapshot_ok, f"hash must be {'set' if has_hash else 'NULL'} for {status}"


async def test_d048_hash_is_stored_on_approve_and_not_on_reject(
    client, session
) -> None:
    """A: a pending manual-review post gets its hash only from the approve
    endpoint; the reject endpoint leaves it NULL."""
    channel_id = await _channel(client, "tg_d048_approve")
    item_id = await _item(client, "d048_approve", body=CLAIMS_TEXT)
    first = (await _publish(client, item_id, channel_id, mode="manual_review")).json()
    second = (await _publish(client, item_id, channel_id, mode="manual_review")).json()
    none_before = [
        await _hash_of(session, pid) for pid in (first["id"], second["id"])
    ] == [None, None]
    assert none_before, "a pending row must not carry a hash"

    approved = await client.post(
        f"/api/v1/content/publications/{first['id']}/approve", headers=PROTECTED
    )
    rejected = await client.post(
        f"/api/v1/content/publications/{second['id']}/reject", headers=PROTECTED
    )
    codes_ok = (approved.status_code, rejected.status_code) == (200, 200)
    assert codes_ok, f"approve/reject: HTTP {approved.status_code}/{rejected.status_code}"
    approved_hash = await _hash_of(session, first["id"])
    matches = approved_hash == _expected_hash(ITEM_TITLE, CLAIMS_TEXT)
    assert matches, "the approve endpoint must store the hash of the approved text"
    rejected_hash = await _hash_of(session, second["id"])
    assert rejected_hash is None, "a rejected row must not carry a hash"


async def _d048_approved_row(
    client: httpx.AsyncClient, tag: str, scenario: str, mode: str = "auto"
) -> tuple[int, int, str]:
    """(item id, publication id, raw approved text) — a publication of the
    ITEM text, human-approved when the request leaves it pending."""
    body = CLAIMS_TEXT if scenario == "claims" else CLEAN_TEXT
    cta = CTA_LINE if scenario == "cta" else None
    channel_id = await _channel(client, "tg_d048_" + tag[:24])
    item_id = await _item(client, tag, body=body)
    created = await _publish(client, item_id, channel_id, mode=mode, cta_text=cta)
    publication = created.json()
    created_ok = created.status_code == 201
    assert created_ok, f"publication: HTTP {created.status_code}"
    publication_id = publication["id"]
    if publication["status"] == "pending":
        approved = await client.post(
            f"/api/v1/content/publications/{publication_id}/approve",
            headers=PROTECTED,
        )
        assert approved.status_code == 200, f"approve: HTTP {approved.status_code}"
    return item_id, publication_id, f"{ITEM_TITLE}\n\n{body}"


@pytest.mark.parametrize(
    ("scenario", "mode"),
    [
        pytest.param("clean", "auto", id="auto_clean"),
        pytest.param("claims", "manual_review", id="manual_review_income_claim"),
        pytest.param("cta", "auto", id="cta_line"),
    ],
)
async def test_d048_resend_allows_unchanged_text_without_a_gate_rerun(
    client, session, session_factory, monkeypatch, scenario, mode
) -> None:
    """B: the text is the approved one → resend (published → an approved
    clone with the SAME hash) succeeds, the compliance gates are not
    re-run (tripwire), and what is posted is the approved text."""
    tag = f"d048_resend_{scenario}"
    _, publication_id, raw = await _d048_approved_row(client, tag, scenario, mode)
    cta = CTA_LINE if scenario == "cta" else None
    approved_hash = await _hash_of(session, publication_id)
    snapshot_ok = approved_hash == _expected_hash(ITEM_TITLE, raw.split("\n\n", 1)[1], cta)
    assert snapshot_ok, "precondition: the approved row must carry the expected hash"
    _forbid_gate_rerun(monkeypatch)

    first, first_posted = await _deliver(session_factory, publication_id)
    precondition = _outcome_is(first, delivered=1, failed=0)
    assert precondition, "precondition: the row must be delivered"

    res = await _requeue(client, publication_id, "resend")
    allowed = res.status_code == 200
    assert allowed, f"resend of unchanged text must succeed, got HTTP {res.status_code}"
    target = res.json()
    is_new_row = target["id"] != publication_id
    assert is_new_row, "resend must create a NEW publication"
    original_kept = await _status(session, publication_id) == "published"
    assert original_kept, "the delivered original must stay published"
    target_id = target["id"]
    approved_state = target["status"] == "approved"
    assert approved_state, f"the clone must be approved, got {target['status']}"
    same_hash = await _hash_of(session, target_id) == approved_hash
    assert same_hash, f"the clone must carry the approved hash unchanged"

    outcome, posted = await _deliver(session_factory, target_id)
    delivered = _outcome_is(outcome, delivered=1, failed=0)
    assert delivered, f"the re-queued row must be delivered: {outcome}"
    if cta:
        posted_approved = bool(posted) and posted[0].startswith(raw + f"\n\n{cta}: ")
    else:
        posted_approved = posted == [raw]
    assert posted_approved, "the posted text must be the approved text"
    assert posted == first_posted, "the clone must post exactly the delivered text"


D048_EDITS = [
    pytest.param(
        "Title", INCOME_CLAIM + " " + ATTRIBUTION, id="non_compliant_edit"
    ),
    pytest.param("Title", CLEAN_TEXT + ADDED_SENTENCE, id="compliant_sentence_added"),
    pytest.param("Another title", CLEAN_TEXT, id="title_only"),
    pytest.param("title", CLEAN_TEXT, id="title_case_only"),
    pytest.param("Title", CLEAN_TEXT + "\n", id="trailing_newline_only"),
    pytest.param("Title", CLEAN_TEXT.replace(" ", "  ", 1), id="double_space_only"),
]


@pytest.mark.parametrize(("title", "body"), D048_EDITS)
async def test_d048_resend_refuses_changed_text(
    client, session, session_factory, title, body
) -> None:
    """C: any edit of the approved text — non-compliant, compliant,
    title-only, even a whitespace or letter-case change — refuses the
    resend with 422 «changed after approval» and creates no clone. The
    delivered row is left exactly as it was."""
    item_id, publication_id = await _translation_publication(client, "d048_resend")
    await _deliver(session_factory, publication_id)
    state_before = ("published", await _blocked_reason(session, publication_id))
    count_before = await _publication_count(session, item_id)
    assert state_before[0] == "published", "precondition: must be published"
    edit = await _add_translation(client, item_id, title, body)
    assert edit == 201, f"precondition: the edit must pass, got HTTP {edit}"

    res = await _requeue(client, publication_id, "resend")
    refused = res.status_code == 422
    assert refused, f"resend must refuse changed text, got HTTP {res.status_code}"
    named = _mentions(res, "changed after approval")
    assert named, "the refusal must say the text changed after approval"
    state_after = (
        await _status(session, publication_id),
        await _blocked_reason(session, publication_id),
    )
    assert state_after == state_before, f"resend refusal changed the row: {state_after}"
    no_clone = await _publication_count(session, item_id) == count_before
    assert no_clone, "a refused re-queue must not create a clone"


async def test_d048_resend_refuses_when_the_translation_is_gone(
    client, session, session_factory
) -> None:
    """C: the approval covered the TRANSLATION. Once it is gone the post
    would deliver the item text instead — the resend refuses."""
    channel_id = await _channel(client, "tg_d048_orphan")
    item_id = await _item(client, "d048_orphan")
    translation_id = await _translation_id(client, item_id, "d048_orphan")
    publication_id = (
        await _publish(client, item_id, channel_id, translation_id)
    ).json()["id"]
    await _deliver(session_factory, publication_id)
    state_before = "published"
    count_before = await _publication_count(session, item_id)
    await _detach_translation(session, translation_id, publication_id)

    res = await _requeue(client, publication_id, "resend")
    refused = res.status_code == 422
    assert refused, f"resend must refuse, got HTTP {res.status_code}"
    named = _mentions(res, "changed after approval")
    assert named, "the refusal must say the text changed after approval"
    unchanged = await _status(session, publication_id) == state_before
    assert unchanged, "a refused re-queue must leave the row status unchanged"
    no_clone = await _publication_count(session, item_id) == count_before
    assert no_clone, "a refused re-queue must not create a clone"


LEGACY_GATE_EDITS = [
    pytest.param("Title", CLEAN_TEXT, 200, None, id="clean_text"),
    pytest.param(
        "Title", INCOME_CLAIM + " " + ATTRIBUTION, 422, "income claims",
        id="income_claims_edit",
    ),
    pytest.param(
        "Title", "ГАРАНТИРОВАННЫЙ ДОХОД. " + ATTRIBUTION, 422, "income claims",
        id="uppercase_claim_edit",
    ),
    pytest.param(
        "Title", "Guaranteed income for everyone. Independent Distributor",
        422, "income claims", id="english_claim_edit",
    ),
    pytest.param(
        "Title", "Красивые направления и отели к отпуску. Просто текст.", 422,
        "attribution", id="attribution_missing_edit",
    ),
]


@pytest.mark.parametrize(("title", "body", "code", "needle"), LEGACY_GATE_EDITS)
async def test_d048_legacy_row_falls_back_to_the_hard_gates(
    client, session, session_factory, title, body, code, needle
) -> None:
    """D + J: a row approved before the snapshot existed
    (approved_text_hash NULL) is not judged by the hash. Unchanged text is
    re-queued and delivered; text that fails a hard gate is refused naming
    THAT gate — and the refusal is not the «changed after approval» one."""
    item_id, publication_id = await _translation_publication(client, "d048_leg")
    await _deliver(session_factory, publication_id)
    row = await session.get(ContentPublication, publication_id)
    row.approved_text_hash = None  # the row was approved before D-048
    await session.commit()
    if title != "Title" or body != CLEAN_TEXT:
        edit = await _add_translation(client, item_id, title, body)
        assert edit == 201, f"precondition: the edit must pass, got HTTP {edit}"

    res = await _requeue(client, publication_id, "resend")
    got_code = res.status_code == code
    assert got_code, f"legacy resend: expected HTTP {code}, got {res.status_code}"
    not_a_hash_refusal = not _mentions(res, "changed after approval")
    assert not_a_hash_refusal, "a legacy row has no snapshot: the hash rule must not speak"
    if code == 422:
        named = _mentions(res, needle)
        assert named, f"the refusal must name the gate {needle!r}"
        still = await _status(session, publication_id) == (
            "published"
        )
        assert still, "a refused legacy re-queue must leave the row unchanged"
        no_clone = (await _publication_count(session, item_id)) == 1
        assert no_clone, "a refused legacy re-queue must not create a clone"
        return
    target = res.json()
    snapshot_gained = await _hash_of(session, target["id"]) is not None
    assert snapshot_gained, (
        "a legacy row gains its snapshot at the re-queue: "
        "this text has just passed the hard gates"
    )
    outcome, posted = await _deliver(session_factory, target["id"])
    delivered = _outcome_is(outcome, delivered=1, failed=0)
    assert delivered, f"a legacy row with clean text must still be delivered: {outcome}"
    assert posted == [f"Title d048_leg\n\n{body}"], "unexpected posted text"


@pytest.mark.parametrize(
    "edited",
    ["item_title", "item_body", "translation_title", "translation_body", "cta_text"],
)
async def test_d048_delivery_blocks_text_edited_after_approval(
    session, session_factory, edited
) -> None:
    """E: an approved row whose title / body / CTA line is edited (DB level)
    after the approval is NOT sent — the bot raises on any send — and ends
    up `blocked` with the D-048 reason. The loop result keeps its shape."""
    channel = await make_channel(session, code=f"tg_d048_e_{edited}", chat_id="@d048_e")
    item = await make_item(session, title=ITEM_TITLE)
    translation = None
    if edited.startswith("translation"):
        translation = ContentTranslation(
            content_item_id=item.id, language="en", title="Title", body_text=CLEAN_TEXT
        )
        session.add(translation)
        await session.commit()
        await session.refresh(translation)
    publication = await request_publication(
        session,
        item.id,
        translation.id if translation is not None else None,
        channel.id,
        "auto",
        None,
        cta_text=CTA_LINE if edited == "cta_text" else None,
    )
    assert publication.status == "approved", "precondition: auto-approved"
    assert await _hash_of(session, publication.id), "precondition: hash is set"

    if edited == "item_title":
        item.title = "Другой заголовок"
    elif edited == "item_body":
        item.body_text = CLEAN_TEXT + ADDED_SENTENCE
    elif edited == "translation_title":
        translation.title = "Another title"
    elif edited == "translation_body":
        translation.body_text = CLEAN_TEXT + ADDED_SENTENCE
    else:
        publication.cta_text = "Читать далее"
    await session.commit()

    outcome = await process_pending_publications(_RaisingBot(), session_factory)
    shape_ok = _outcome_is(outcome, delivered=0, failed=0)
    assert shape_ok, f"an edited row must be neither sent nor failed: {outcome}"
    status = await _status(session, publication.id)
    assert status == "blocked", f"the edited row must be blocked, got {status}"
    reason = await _blocked_reason(session, publication.id)
    assert reason == TEXT_CHANGED_REASON, "unexpected blocked_reason"


async def test_d048_delivery_blocks_only_the_edited_row(
    session, session_factory
) -> None:
    """E: in one loop pass the edited row is blocked and the unchanged
    approved row next to it is still delivered."""
    channel = await make_channel(session, code="tg_d048_e_mix", chat_id="@d048_mix")
    edited_item = await make_item(session, title="Edited", external_url="https://e.com/1")
    clean_item = await make_item(session, title="Clean", external_url="https://e.com/2")
    edited = await request_publication(session, edited_item.id, None, channel.id, "auto", None)
    clean = await request_publication(session, clean_item.id, None, channel.id, "auto", None)
    edited_item.body_text = CLEAN_TEXT + ADDED_SENTENCE
    await session.commit()

    bot = _RecordingBot()
    outcome = await process_pending_publications(bot, session_factory)
    mixed = _outcome_is(outcome, delivered=1, failed=0)
    assert mixed, f"exactly the unchanged row must be delivered: {outcome}"
    blocked = await _status(session, edited.id) == "blocked"
    assert blocked, "the edited row must be blocked"
    delivered = await _status(session, clean.id) == "published"
    assert delivered, "the unchanged row must be delivered"
    assert bot.texts == [f"Clean\n\n{clean_item.body_text}"], "unexpected posted text"


async def test_d048_legacy_row_is_not_blocked_by_the_delivery_check(
    session, session_factory
) -> None:
    """E (legacy): an approved row WITHOUT a snapshot is not touched by the
    delivery-time check — even when its text was edited after the approval."""
    channel = await make_channel(session, code="tg_d048_e_leg", chat_id="@d048_leg")
    item = await make_item(session, title=ITEM_TITLE)
    publication = await request_publication(session, item.id, None, channel.id, "auto", None)
    publication.approved_text_hash = None  # approved before D-048
    item.body_text = CLEAN_TEXT + ADDED_SENTENCE
    await session.commit()

    outcome, posted = await _deliver(session_factory, publication.id)
    delivered = _outcome_is(outcome, delivered=1, failed=0)
    assert delivered, f"a legacy row must still be delivered: {outcome}"
    published = await _status(session, publication.id) == "published"
    assert published, "the legacy row must be published"


def test_d048_cta_is_part_of_the_hash() -> None:
    """F: two publications differing only in the CTA line have different
    snapshots; the value is the plain SHA-256 of title + body + CTA line."""
    base = approved_text_hash(ITEM_TITLE, CLEAN_TEXT, None)
    first = approved_text_hash(ITEM_TITLE, CLEAN_TEXT, CTA_LINE)
    second = approved_text_hash(ITEM_TITLE, CLEAN_TEXT, "Читать далее")
    empty_cta_same = approved_text_hash(ITEM_TITLE, CLEAN_TEXT, "") == base
    assert empty_cta_same, "an empty CTA must behave as no CTA"
    differ = first != second and first != base and second != base
    assert differ, "the CTA line must change the snapshot"
    exact = first == _expected_hash(ITEM_TITLE, CLEAN_TEXT, CTA_LINE)
    assert exact, "the snapshot must be SHA-256 of the title, body and CTA line"


@pytest.mark.parametrize("edited_part", ["other_language", "published_source"])
async def test_d048_only_the_published_text_is_hashed(
    client, session, session_factory, edited_part
) -> None:
    """Bypass hunt: a publication delivers ONE text (its translation, or
    the item text when it has none). The other language is not delivered,
    so editing it neither changes the snapshot nor blocks the delivery."""
    channel_id = await _channel(client, "tg_d048_lang")
    item_id = await _item(client, "d048_lang")
    translation_id = await _translation_id(client, item_id, "d048_lang")
    published_translation = edited_part == "other_language"
    publication = await _publish(
        client, item_id, channel_id, translation_id if published_translation else None
    )
    publication_id = publication.json()["id"]
    snapshot = await _hash_of(session, publication_id)

    if published_translation:  # the RU item text (not delivered) is edited
        row = await session.get(ContentItem, item_id)
        row.body_text = INCOME_CLAIM + " " + ATTRIBUTION
        await session.commit()
    else:  # the EN translation (not delivered) is edited through the API
        edit = await _add_translation(client, item_id, "Title", INCOME_CLAIM)
        assert edit == 201, f"precondition: the edit must pass, got HTTP {edit}"

    outcome, posted = await _deliver(session_factory, publication_id)
    delivered = _outcome_is(outcome, delivered=1, failed=0)
    assert delivered, f"an edit outside the published text must not block: {outcome}"
    unchanged = await _hash_of(session, publication_id) == snapshot
    assert unchanged, "the snapshot covers the published text only"
    expected = (
        "Title d048_lang\n\n" + CLEAN_TEXT
        if published_translation
        else f"{ITEM_TITLE}\n\n{CLEAN_TEXT}"
    )
    assert posted == [expected], "unexpected posted text"


# --- D-048: POST /deliver with a token configured -----------------------------
# The endpoint builds an aiogram Bot; here that class is replaced by a fake,
# the token is a fake one and a DNS tripwire is active — nothing can leave
# the machine.

FAKE_BOT_TOKEN = "7000000001:qa-fake-token-never-sent"


class _FakeTelegramBot:
    """Stands in for aiogram.Bot: records sends, never touches the network."""

    last: "_FakeTelegramBot | None" = None

    def __init__(self, token: str) -> None:
        self.session = self  # deliver_publication_now closes bot.session
        self.sent: list[str] = []
        _FakeTelegramBot.last = self

    async def send_message(self, chat_id, text, entities=None, **kwargs):
        self.sent.append(text)
        return FakeMessage()

    async def send_photo(self, chat_id, photo, caption=None, **kwargs):
        self.sent.append(caption or "")
        return FakeMessage()

    async def send_video(self, chat_id, video, caption=None, **kwargs):
        # D-085: the extractor path delivers videos too
        self.sent.append(caption or "")
        return FakeMessage()

    async def send_media_group(self, chat_id, media, **kwargs):
        self.sent.append("(media group)")
        return [FakeMessage()]

    async def close(self) -> None:
        return None


@pytest.fixture
def fake_telegram(monkeypatch, no_network, session_factory):
    """A fake token + a fake Bot class + the test session factory for the
    endpoint's immediate-delivery dependency."""
    monkeypatch.setattr(get_settings(), "bot_token", FAKE_BOT_TOKEN)
    monkeypatch.setattr("aiogram.Bot", _FakeTelegramBot)
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    _FakeTelegramBot.last = None
    yield _FakeTelegramBot
    app.dependency_overrides.pop(get_session_factory, None)


async def _deliver_now(client: httpx.AsyncClient, publication_id: int):
    return await client.post(
        f"/api/v1/content/publications/{publication_id}/deliver", headers=PROTECTED
    )


async def _link_is_active(session, publication_id: int) -> bool | None:
    link_id = await _column(session, publication_id, ContentPublication.cta_share_link_id)
    if link_id is None:
        return None
    return (
        await session.execute(
            select(ShareLink.is_active).where(ShareLink.id == link_id)
        )
    ).scalar_one()


async def test_d048_deliver_endpoint_publishes_with_a_fake_bot(
    client, session, fake_telegram, no_network
) -> None:
    """I: with a token configured the endpoint delivers the approved row:
    HTTP 200, status `published`, exactly one send carrying the approved
    text, the row published, no network lookup."""
    _, publication_id, raw = await _d048_approved_row(client, "d048_dlv_ok", "clean")
    res = await _deliver_now(client, publication_id)
    ok = res.status_code == 200
    assert ok, f"deliver: HTTP {res.status_code}"
    body = res.json()
    reported = body["status"] == "published"
    assert reported, f"deliver must report the real status, got {body.get('status')}"
    outcome_ok = body["outcome"] == {"delivered": 1, "failed": 0}
    assert outcome_ok, f"unexpected outcome: {body.get('outcome')}"
    published = await _status(session, publication_id) == "published"
    assert published, "the row must be published after /deliver"
    sent = fake_telegram.last.sent if fake_telegram.last is not None else None
    one_send = sent == [raw]
    assert one_send, "exactly one send with the approved text is expected"
    no_lookups = no_network == []
    assert no_lookups, f"outbound DNS lookups attempted: {no_network}"


async def test_d048_deliver_endpoint_reports_blocked_and_releases_the_cta_link(
    client, session, fake_telegram, no_network
) -> None:
    """I: an edit after the approval — /deliver sends nothing, reports
    `blocked`, the row is blocked with the D-048 reason and the campaign
    link of the never-delivered post is deactivated."""
    item_id, publication_id, _ = await _d048_approved_row(
        client, "d048_dlv_block", "cta"
    )
    link_live_before = await _link_is_active(session, publication_id)
    assert link_live_before is True, "precondition: the CTA link is active"
    row = await session.get(ContentItem, item_id)
    row.body_text = CLEAN_TEXT + ADDED_SENTENCE
    await session.commit()

    res = await _deliver_now(client, publication_id)
    ok = res.status_code == 200
    assert ok, f"deliver: HTTP {res.status_code}"
    body = res.json()
    reported = body["status"] == "blocked"
    assert reported, f"deliver must report the real status, got {body.get('status')}"
    outcome_ok = body["outcome"] == {"delivered": 0, "failed": 0}
    assert outcome_ok, f"unexpected outcome: {body.get('outcome')}"
    sent = fake_telegram.last.sent if fake_telegram.last is not None else ["no bot"]
    nothing_sent = sent == []
    assert nothing_sent, "text edited after approval must not be sent"
    blocked = await _status(session, publication_id) == "blocked"
    assert blocked, "the row must be blocked"
    reason = await _blocked_reason(session, publication_id)
    assert reason == TEXT_CHANGED_REASON, "unexpected blocked_reason"
    link_off = await _link_is_active(session, publication_id) is False
    assert link_off, "the CTA link of a never-delivered post must be deactivated"
    no_lookups = no_network == []
    assert no_lookups, f"outbound DNS lookups attempted: {no_network}"


async def test_d048_deliver_endpoint_blocked_clone_keeps_the_link_live(
    client, session, fake_telegram
) -> None:
    """I: a resend clone shares its CTA link with the delivered original —
    blocking the clone at delivery must not deactivate the live link."""
    item_id, publication_id, _ = await _d048_approved_row(
        client, "d048_dlv_clone", "cta"
    )
    first = await _deliver_now(client, publication_id)
    assert first.status_code == 200 and first.json()["status"] == "published"
    resend = await _requeue(client, publication_id, "resend")
    assert resend.status_code == 200, f"resend: HTTP {resend.status_code}"
    clone_id = resend.json()["id"]
    row = await session.get(ContentItem, item_id)
    row.body_text = CLEAN_TEXT + ADDED_SENTENCE
    await session.commit()

    res = await _deliver_now(client, clone_id)
    ok = res.status_code == 200
    assert ok, f"deliver: HTTP {res.status_code}"
    reported = res.json()["status"] == "blocked"
    assert reported, f"deliver must report the real status, got {res.json().get('status')}"
    clone_blocked = await _status(session, clone_id) == "blocked"
    assert clone_blocked, "the edited clone must be blocked"
    original_kept = await _status(session, publication_id) == "published"
    assert original_kept, "the delivered original must stay published"
    link_live = await _link_is_active(session, clone_id) is True
    assert link_live, "a link live in the channel must stay active"


async def test_d048_deliver_endpoint_refuses_a_row_that_is_not_approved(
    client, session, fake_telegram
) -> None:
    """I (negative): only an approved row is delivered on demand."""
    _, publication_id, _ = await _d048_approved_row(client, "d048_dlv_404", "clean")
    row = await session.get(ContentPublication, publication_id)
    row.status = "failed"
    await session.commit()
    res = await _deliver_now(client, publication_id)
    refused = res.status_code == 404
    assert refused, f"a failed row is not deliverable, got HTTP {res.status_code}"
    sent = fake_telegram.last.sent if fake_telegram.last is not None else []
    assert sent == [], "nothing may be sent"

