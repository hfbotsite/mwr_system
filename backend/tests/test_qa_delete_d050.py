"""Independent QA gate for D-050 (delete everywhere, «Повторить» removed).

Written by qa-engineer. Runs on the shared test DB with ONE difference to
the project fixtures: the SQLite connections are opened with
``PRAGMA foreign_keys=ON`` (module-level ``engine`` fixture), so the
ON DELETE RESTRICT / SET NULL rules of the real PostgreSQL schema are
enforced here too — the stock fixtures do not enforce them on SQLite.
"""

import datetime
import inspect
import os
import re
from pathlib import Path

import httpx
import pytest
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.db import get_session
from app.main import app
from app.models import Base
from app.models.content import (
    CampaignExpense,
    ContentItem,
    ContentPublication,
    ContentTranslation,
    MediaAsset,
    PublishingChannel,
)
from app.models.marketing import ShareLink, TouchEvent
from app.models.seed import (
    seed_consent_types,
    seed_countries,
    seed_crm,
    seed_intents,
)
from app.services import content as content_service
from app.services.media_storage import save_media_file

from conftest import PROTECTED, bearer, make_user
from tests.test_analytics_api import CLEAN_TEXT

ATTRIBUTION = "Материал подготовлен независимым дистрибьютором."
BODY = f"{CLEAN_TEXT} {ATTRIBUTION}"
ALL_STATUSES = ("published", "approved", "pending", "blocked", "failed", "rejected")


# --- fixtures: the project ones, with SQLite foreign keys enforced --------

@pytest.fixture
async def engine():
    engine = create_async_engine(os.environ["TEST_DATABASE_URL"], echo=False)

    @event.listens_for(engine.sync_engine, "connect")
    def _enforce_fk(dbapi_conn, _record):  # pragma: no cover - driver hook
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def session_factory(engine):
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
async def session(session_factory):
    async with session_factory() as db:
        await seed_crm(db)
        await seed_countries(db)
        await seed_intents(db)
        await seed_consent_types(db)
        yield db


@pytest.fixture
async def client(session_factory) -> httpx.AsyncClient:
    async def _override_get_session():
        async with session_factory() as db:
            yield db

    app.dependency_overrides.clear()
    app.dependency_overrides[get_session] = _override_get_session
    async with session_factory() as db:
        await seed_crm(db)
        await seed_countries(db)
        await seed_intents(db)
        await seed_consent_types(db)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest.fixture
def media_dir(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "media"
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(root))
    return root


@pytest.fixture
async def owner(client):
    return await make_user(client, "qa-owner-d050@example.com", role_codes=["owner"])


# --- helpers ----------------------------------------------------------------

async def _count(session, model, *where) -> int:
    stmt = select(func.count()).select_from(model).where(*where)
    return (await session.scalar(stmt)) or 0


async def _ids(session, model):
    return set((await session.execute(select(model.id))).scalars().all())


async def _clean(session) -> None:
    for model in (CampaignExpense, TouchEvent, ContentPublication,
                  ContentTranslation, MediaAsset, ContentItem, ShareLink):
        await session.execute(model.__table__.delete())
    await session.commit()


async def _set_status(session, publication_id: int, status: str) -> None:
    row = await session.get(ContentPublication, publication_id)
    row.status = status
    if status == "published":
        row.published_message_id = "4242"
        row.published_at = datetime.datetime(2026, 12, 7, tzinfo=datetime.timezone.utc)
    elif status in ("failed", "blocked", "rejected"):
        row.blocked_reason = f"qa {status}"
    await session.commit()


async def _add_photo(client, item_id: int, media_dir: Path, name: str,
                     rights: str = "confirmed") -> tuple[int, str]:
    key = save_media_file(item_id, name, b"\xff\xd8\xffjpeg-bytes")
    res = await client.post(
        f"/api/v1/content/items/{item_id}/media",
        json={"file_key": key, "rights_status": rights},
        headers=PROTECTED,
    )
    assert res.status_code == 201, res.text
    assert (media_dir / key).is_file(), "precondition: file is stored"
    return res.json()["id"], key


async def _material(client, owner, session, media_dir, tag, *, photos=2,
                    cta="Читать далее") -> dict:
    """A material with a translation, photos and SIX publications — one per
    status. Every publication carries its own campaign share link."""
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": f"qa_d050_{tag}", "chat_id": f"@qa_d050_{tag}", "language": "ru"},
        headers=bearer(owner["token"]),
    )
    assert channel.status_code == 201, channel.text
    channel_id = channel.json()["id"]
    item = await client.post(
        "/api/v1/content/items",
        json={"title": f"Пост QA {tag}", "body_text": BODY},
        headers=bearer(owner["token"]),
    )
    assert item.status_code == 201, item.text
    item_id = item.json()["id"]
    translation = await client.post(
        f"/api/v1/content/items/{item_id}/translations",
        json={"language": "en", "title": f"QA {tag} EN", "body_text": CLEAN_TEXT},
        headers=bearer(owner["token"]),
    )
    assert translation.status_code == 201, translation.text
    photo_ids, keys = [], []
    for n in range(photos):
        media_id, key = await _add_photo(client, item_id, media_dir, f"p{n}.jpg")
        photo_ids.append(media_id)
        keys.append(key)
    pubs = {}
    for status in ALL_STATUSES:
        res = await client.post(
            "/api/v1/content/publications",
            json={"content_item_id": item_id, "channel_id": channel_id,
                  "mode": "manual_review" if status == "rejected" else "auto",
                  "translation_id": translation.json()["id"] if status == "published" else None,
                  "cta_text": cta},
            headers=bearer(owner["token"]),
        )
        assert res.status_code == 201, res.text
        pubs[status] = res.json()["id"]
        await _set_status(session, pubs[status], status)
    links = {
        (await session.get(ContentPublication, pub_id)).cta_share_link_id
        for pub_id in pubs.values()
    }
    assert len(links) == 6, "precondition: one campaign link per publication"
    return {"item": item_id, "pubs": pubs, "translation": translation.json()["id"],
            "channel": channel_id, "links": links, "media": photo_ids, "keys": keys}


async def _snapshot(session):
    """Everything that must NOT change when one material is deleted."""
    from app.models.identity import User

    return {
        "users": await _ids(session, User),
        "channels": await _ids(session, PublishingChannel),
        "links": await _ids(session, ShareLink),
    }


async def _exists(session, model, row_id) -> bool:
    """DB-backed lookup (session.get() may return a stale identity-map
    object that the test itself still references)."""
    return (
        await session.scalar(select(func.count()).select_from(model).where(model.id == row_id))
    ) > 0


async def _assert_erased(session, mat, media_dir, *, kept_links=()):
    assert not await _exists(session, ContentItem, mat["item"]), "item row"
    assert not await _exists(session, ContentTranslation, mat["translation"]), "translation row"
    for status, pub_id in mat["pubs"].items():
        assert not await _exists(session, ContentPublication, pub_id), f"publication {status}"
    # no orphan rows may survive anywhere (the material's id in any table)
    assert await _count(session, ContentPublication,
                        ContentPublication.content_item_id == mat["item"]) == 0
    assert await _count(session, ContentTranslation,
                        ContentTranslation.content_item_id == mat["item"]) == 0
    assert await _count(session, MediaAsset,
                        MediaAsset.content_item_id == mat["item"]) == 0
    for media_id in mat["media"]:
        assert not await _exists(session, MediaAsset, media_id), f"media row {media_id}"
    for key in mat["keys"]:
        assert not (media_dir / key).exists(), f"stored file {key}"
    for link_id in mat["links"]:
        stmt = select(ShareLink.is_active).where(ShareLink.id == link_id)
        active = (await session.execute(stmt)).scalar_one_or_none()
        if link_id in kept_links:
            assert active is False, f"link {link_id} kept and switched off"
        else:
            assert active is None, f"campaign link {link_id} must be gone"


# --- A: full erase ----------------------------------------------------------

async def test_A_item_delete_erases_every_status_translation_media_files_links(
    client, session, owner, media_dir
):
    await _clean(session)
    mat = await _material(client, owner, session, media_dir, "full")
    other_file = media_dir / "unrelated.jpg"
    other_file.write_bytes(b"not ours")

    res = await client.delete(
        f"/api/v1/content/items/{mat['item']}", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    assert res.json()["deleted"] == mat["item"]
    assert sorted(res.json()["publication_ids"]) == sorted(mat["pubs"].values())

    await _assert_erased(session, mat, media_dir)
    assert other_file.exists(), "files outside the material are untouched"
    # nothing is left in the content tables
    assert await _count(session, ContentItem) == 0
    assert await _count(session, ContentPublication) == 0
    assert await _count(session, ContentTranslation) == 0
    assert await _count(session, MediaAsset) == 0
    assert await _count(session, ShareLink) == 0
    # the API agrees with the DB
    token = bearer(owner["token"])
    assert (await client.get("/api/v1/content/items", headers=token)).json()["items"] == []
    assert (await client.get("/api/v1/content/publications", headers=token)).json() == {
        "total": 0, "items": []
    }
    assert (await client.get(f"/api/v1/content/items/{mat['item']}", headers=token)).status_code == 404
    assert (await client.get(
        f"/api/v1/content/items/{mat['item']}/translations", headers=token
    )).json() == []
    assert (await client.get("/api/v1/media/assets", headers=token)).json() == []


async def test_A_media_rows_of_every_rights_status_go(
    client, session, owner, media_dir
):
    """unknown/denied registry rows (not only confirmed ones) are erased too."""
    await _clean(session)
    channel = await client.post(
        "/api/v1/content/channels", json={"code": "qa_d050_rights", "chat_id": "@qa_rights"},
        headers=bearer(owner["token"]),
    )
    item = (await client.post(
        "/api/v1/content/items", json={"title": "Права", "body_text": BODY},
        headers=bearer(owner["token"]),
    )).json()["id"]
    unknown = await _add_photo(client, item, media_dir, "u.jpg", rights="unknown")
    denied = await _add_photo(client, item, media_dir, "d.jpg", rights="denied")
    confirmed = await _add_photo(client, item, media_dir, "c.jpg")
    assert channel.status_code == 201

    res = await client.delete(f"/api/v1/content/items/{item}", headers=bearer(owner["token"]))
    assert res.status_code == 200, res.text
    for media_id in (unknown[0], denied[0], confirmed[0]):
        assert not await _exists(session, MediaAsset, media_id)
    for key in (unknown[1], denied[1], confirmed[1]):
        assert not (media_dir / key).exists()


async def test_A_item_without_publications_and_without_media(
    client, session, owner, media_dir
):
    """Boundary: a bare material — nothing to erase besides the row."""
    await _clean(session)
    item = (await client.post(
        "/api/v1/content/items", json={"title": "Пустой", "body_text": BODY},
        headers=bearer(owner["token"]),
    )).json()["id"]

    res = await client.delete(f"/api/v1/content/items/{item}", headers=bearer(owner["token"]))
    assert res.status_code == 200, res.text
    assert res.json() == {"deleted": item, "publication_ids": []}
    assert not await _exists(session, ContentItem, item)


# --- B: the publications route erases the whole material -------------------

@pytest.mark.parametrize("used_status", ALL_STATUSES)
async def test_B_publications_route_each_id_erases_the_whole_material(
    client, session, owner, media_dir, used_status
):
    await _clean(session)
    mat = await _material(client, owner, session, media_dir, f"route_{used_status}")

    res = await client.delete(
        f"/api/v1/content/publications/{mat['pubs'][used_status]}",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 200, res.text
    assert res.json()["deleted"] == mat["item"]
    assert sorted(res.json()["publication_ids"]) == sorted(mat["pubs"].values())
    await _assert_erased(session, mat, media_dir)


# --- C: links with touches / expenses are kept, deactivated ----------------

async def test_C_link_with_touches_is_kept_deactivated_touches_remain(
    client, session, owner, media_dir
):
    await _clean(session)
    mat = await _material(client, owner, session, media_dir, "touch")
    link_id = sorted(mat["links"])[0]
    session.add(TouchEvent(share_link_id=link_id, telegram_user_id=7, raw_payload="start"))
    await session.commit()

    res = await client.delete(
        f"/api/v1/content/items/{mat['item']}", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    await _assert_erased(session, mat, media_dir, kept_links=(link_id,))
    assert await _count(session, TouchEvent) == 1, "touch events remain"
    kept = (await session.execute(select(TouchEvent))).scalars().one()
    assert kept.share_link_id == link_id, "the touch still points at its link"


async def test_C_link_with_expense_is_kept_deactivated_no_500(
    client, session, owner, media_dir
):
    """CampaignExpense.share_link_id is ON DELETE RESTRICT: with foreign
    keys enforced, deleting the link would raise IntegrityError -> 500."""
    await _clean(session)
    mat = await _material(client, owner, session, media_dir, "money")
    link_id = sorted(mat["links"])[0]
    session.add(CampaignExpense(
        share_link_id=link_id, amount=10, currency="USD",
        expense_date=datetime.date(2026, 12, 7),
    ))
    await session.commit()

    res = await client.delete(
        f"/api/v1/content/publications/{mat['pubs']['pending']}",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 200, res.text
    await _assert_erased(session, mat, media_dir, kept_links=(link_id,))
    assert await _count(session, CampaignExpense) == 1, "the expense remains"
    expense = (await session.execute(select(CampaignExpense))).scalars().one()
    assert expense.share_link_id == link_id


async def test_C_link_with_touch_and_expense_together(
    client, session, owner, media_dir
):
    await _clean(session)
    mat = await _material(client, owner, session, media_dir, "both")
    link_id = sorted(mat["links"])[0]
    session.add(TouchEvent(share_link_id=link_id, telegram_user_id=9, raw_payload="x"))
    session.add(CampaignExpense(
        share_link_id=link_id, amount=5, currency="EUR",
        expense_date=datetime.date(2026, 12, 7),
    ))
    await session.commit()

    res = await client.delete(
        f"/api/v1/content/items/{mat['item']}", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    await _assert_erased(session, mat, media_dir, kept_links=(link_id,))
    assert await _count(session, TouchEvent) == 1
    assert await _count(session, CampaignExpense) == 1


async def test_C_only_the_link_with_history_survives_its_siblings_go(
    client, session, owner, media_dir
):
    await _clean(session)
    mat = await _material(client, owner, session, media_dir, "mixed")
    links = sorted(mat["links"])
    session.add(TouchEvent(share_link_id=links[1], telegram_user_id=3, raw_payload="y"))
    await session.commit()

    res = await client.delete(
        f"/api/v1/content/items/{mat['item']}", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    await _assert_erased(session, mat, media_dir, kept_links=(links[1],))
    assert await _count(session, ShareLink) == 1


# --- D: neighbours stay intact ---------------------------------------------

async def test_D_other_material_users_channels_links_untouched(
    client, session, owner, media_dir
):
    await _clean(session)
    victim = await _material(client, owner, session, media_dir, "victim")
    keeper = await _material(client, owner, session, media_dir, "keeper")
    keeper_link = sorted(keeper["links"])[0]
    session.add(TouchEvent(share_link_id=keeper_link, telegram_user_id=5, raw_payload="k"))
    # a link that belongs to no publication at all
    stranger = ShareLink(code="QASTRANGER1", source="manual", referrer_type="user",
                         is_active=True)
    session.add(stranger)
    # a media row that belongs to no material
    orphan_key = save_media_file(0, "orphan.jpg", b"\xff\xd8\xfforphan")
    session.add(MediaAsset(file_key=orphan_key, rights_status="confirmed"))
    await session.commit()
    stranger_id = stranger.id
    orphan_id = (await session.execute(
        select(MediaAsset.id).where(MediaAsset.file_key == orphan_key)
    )).scalar_one()
    before = await _snapshot(session)

    res = await client.delete(
        f"/api/v1/content/items/{victim['item']}", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    assert res.json()["deleted"] == victim["item"]

    await _assert_erased(session, victim, media_dir)
    assert await _exists(session, ContentItem, keeper["item"])
    assert await _exists(session, ContentTranslation, keeper["translation"])
    for pub_id in keeper["pubs"].values():
        assert await _exists(session, ContentPublication, pub_id), "keeper publication"
    for media_id in keeper["media"]:
        assert await _exists(session, MediaAsset, media_id), "keeper media"
    for key in keeper["keys"]:
        assert (media_dir / key).is_file(), "the neighbour's photo file stays"
    for link_id in keeper["links"]:
        assert (await session.get(ShareLink, link_id)).is_active is True
    assert (await session.get(ShareLink, stranger_id)).is_active is True
    assert await _exists(session, MediaAsset, orphan_id)
    assert (media_dir / orphan_key).is_file()
    after = await _snapshot(session)
    assert after["users"] == before["users"]
    assert after["channels"] == before["channels"]
    assert after["links"] == before["links"] - victim["links"]


# --- E: nothing goes to / from Telegram ------------------------------------

async def test_E_delete_never_talks_to_telegram_and_loop_finds_nothing(
    client, session, session_factory, owner, media_dir, monkeypatch
):
    await _clean(session)
    mat = await _material(client, owner, session, media_dir, "tg")
    called = []

    def _boom(name):
        def _f(*args, **kwargs):
            called.append(name)
            raise AssertionError(f"Telegram API used by delete: {name}")
        return _f

    import aiogram
    monkeypatch.setattr(aiogram.Bot, "__init__", _boom("Bot()"))
    for name in ("send_message", "send_photo", "send_media_group",
                 "delete_message", "edit_message_text"):
        monkeypatch.setattr(aiogram.Bot, name, _boom(name))

    res = await client.delete(
        f"/api/v1/content/items/{mat['item']}", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    assert called == []

    class NoBot:
        def __getattr__(self, name):
            raise AssertionError(f"delivery loop reached the bot: {name}")

    for _ in range(2):
        assert await content_service.process_pending_publications(
            NoBot(), session_factory
        ) == {"delivered": 0, "failed": 0}


def test_E_structural_service_has_no_bot_access_and_one_commit():
    """The delete path takes only a session: no bot, no token, one commit."""
    src = inspect.getsource(content_service.delete_content_item_everywhere)
    assert not re.search(r"\b(bot|Bot|aiogram|delete_message|send_)", src.split('"""', 2)[2])
    params = inspect.signature(content_service.delete_content_item_everywhere).parameters
    assert list(params) == ["session", "item_id"]
    body = src.split('"""', 2)[2]
    assert body.count("commit()") == 1, "exactly one commit — nothing half-committed"
    # The only rollback abandons a failed commit and starts the whole
    # delete over (an expense landed on a campaign link a moment ago).
    assert body.count("rollback()") == 1
    assert "return await delete_content_item_everywhere(session, item_id)" in body
    for route in ("delete_content_item", "delete_publication"):
        rbody = inspect.getsource(getattr(_content_api(), route)).split('"""', 2)[2]
        assert "commit" not in rbody, f"{route}: the route must not commit on its own"
        assert "session.delete(" not in rbody, f"{route}: no deletes outside the service"
        assert "os.remove" not in rbody and "unlink" not in rbody
    api_src = inspect.getsource(_content_api())
    assert "/retry" not in api_src, "no retry route in the API module"


def _content_api():
    from app.api.v1 import content as api

    return api


async def test_E_retry_absent_from_the_route_table(client):
    spec = (await client.get("/openapi.json")).json()
    paths = [p for p in spec["paths"] if p.startswith("/api/v1/content") and p.endswith("/retry")]
    assert paths == []
    for p in ("/api/v1/content/items/{item_id}", "/api/v1/content/publications/{publication_id}"):
        assert "delete" in spec["paths"][p], p


# --- F: permissions / 404 ---------------------------------------------------

async def _role(client, owner, code, permissions):
    res = await client.post(
        "/api/v1/roles",
        json={"code": code, "name_ru": code, "name_en": code, "permissions": permissions},
        headers=bearer(owner["token"]),
    )
    assert res.status_code in (200, 201), res.text


async def test_F_manage_only_can_delete_items_not_publications(
    client, session, owner, media_dir
):
    await _clean(session)
    await _role(client, owner, "qa_d050_manage", ["content:read", "content:manage"])
    user = await make_user(client, "qa-manage@example.com", role_codes=["qa_d050_manage"])
    mat = await _material(client, owner, session, media_dir, "perm_m")
    token = bearer(user["token"])

    denied = await client.delete(
        f"/api/v1/content/publications/{mat['pubs']['pending']}", headers=token
    )
    assert denied.status_code == 403, denied.text
    assert await _exists(session, ContentItem, mat["item"]), "403 changed nothing"
    assert await _count(session, ContentPublication) == 6
    for key in mat["keys"]:
        assert (media_dir / key).is_file()

    ok = await client.delete(f"/api/v1/content/items/{mat['item']}", headers=token)
    assert ok.status_code == 200, ok.text
    await _assert_erased(session, mat, media_dir)


async def test_F_publish_only_can_delete_publications_not_items(
    client, session, owner, media_dir
):
    await _clean(session)
    await _role(client, owner, "qa_d050_publish", ["content:read", "content:publish"])
    user = await make_user(client, "qa-publish@example.com", role_codes=["qa_d050_publish"])
    mat = await _material(client, owner, session, media_dir, "perm_p")
    token = bearer(user["token"])

    denied = await client.delete(f"/api/v1/content/items/{mat['item']}", headers=token)
    assert denied.status_code == 403, denied.text
    assert await _exists(session, ContentItem, mat["item"])
    assert await _count(session, ContentPublication) == 6

    ok = await client.delete(
        f"/api/v1/content/publications/{mat['pubs']['published']}", headers=token
    )
    assert ok.status_code == 200, ok.text
    await _assert_erased(session, mat, media_dir)


async def test_F_no_content_permission_and_no_token(client, session, owner, media_dir):
    await _clean(session)
    mat = await _material(client, owner, session, media_dir, "perm_n")
    stranger = await make_user(client, "qa-none@example.com", role_codes=["viewer"])
    for headers in ({}, bearer(stranger["token"])):
        assert (await client.delete(
            f"/api/v1/content/items/{mat['item']}", headers=headers
        )).status_code in (401, 403)
        assert (await client.delete(
            f"/api/v1/content/publications/{mat['pubs']['pending']}", headers=headers
        )).status_code in (401, 403)
    assert await _exists(session, ContentItem, mat["item"])
    assert await _count(session, ContentPublication) == 6
    assert (await client.delete(
        f"/api/v1/content/items/{mat['item']}"
    )).status_code == 401


async def test_F_unknown_and_second_delete_are_404(client, session, owner, media_dir):
    await _clean(session)
    token = bearer(owner["token"])
    assert (await client.delete("/api/v1/content/items/999999", headers=token)).status_code == 404
    assert (await client.delete("/api/v1/content/publications/999999", headers=token)).status_code == 404

    mat = await _material(client, owner, session, media_dir, "twice")
    assert (await client.delete(
        f"/api/v1/content/items/{mat['item']}", headers=token
    )).status_code == 200
    assert (await client.delete(f"/api/v1/content/items/{mat['item']}", headers=token)).status_code == 404
    assert (await client.delete(
        f"/api/v1/content/publications/{mat['pubs']['published']}", headers=token
    )).status_code == 404


async def test_F_non_numeric_ids_are_rejected(client, session, owner, media_dir):
    await _clean(session)
    token = bearer(owner["token"])
    assert (await client.delete("/api/v1/content/items/abc", headers=token)).status_code == 422
    assert (await client.delete("/api/v1/content/publications/-1", headers=token)).status_code in (404, 422)
    assert (await client.delete("/api/v1/content/items/0", headers=token)).status_code in (404, 422)


# --- G: the retry endpoint is gone -----------------------------------------

async def test_G_retry_is_404_and_changes_nothing(client, session, owner, media_dir):
    await _clean(session)
    mat = await _material(client, owner, session, media_dir, "noretry")
    token = bearer(owner["token"])
    before = (await session.execute(
        select(ContentPublication).order_by(ContentPublication.id)
    )).scalars().all()
    snapshot = [(p.id, p.status, p.blocked_reason, p.approved_text_hash) for p in before]

    for pub_id in mat["pubs"].values():
        res = await client.post(
            f"/api/v1/content/publications/{pub_id}/retry", headers=token
        )
        assert res.status_code == 404, (pub_id, res.status_code, res.text)
    # without a token the route is still simply absent (not 401/403)
    assert (await client.post(
        f"/api/v1/content/publications/{mat['pubs']['failed']}/retry"
    )).status_code == 404

    session.expire_all()
    after = (await session.execute(
        select(ContentPublication).order_by(ContentPublication.id)
    )).scalars().all()
    assert [(p.id, p.status, p.blocked_reason, p.approved_text_hash) for p in after] == snapshot
    assert await _exists(session, ContentItem, mat["item"])


# --- I: try to break it -----------------------------------------------------

async def test_I_resend_clone_shares_one_link_both_go(
    client, session, owner, media_dir
):
    """A resend clone shares the original's campaign link: the link is
    removed once (no touches) and the pair is erased together."""
    await _clean(session)
    mat = await _material(client, owner, session, media_dir, "clone")
    original = mat["pubs"]["published"]
    res = await client.post(
        f"/api/v1/content/publications/{original}/resend", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    clone = res.json()
    assert clone["status"] == "approved"
    clone_link = (await session.execute(
        select(ContentPublication.cta_share_link_id).where(ContentPublication.id == clone["id"])
    )).scalar_one()
    original_link = (await session.execute(
        select(ContentPublication.cta_share_link_id).where(ContentPublication.id == original)
    )).scalar_one()
    assert clone_link == original_link, "precondition: the clone shares the campaign link"
    assert await _count(session, ShareLink) == 6, "still exactly one link per campaign link"
    mat["pubs"]["clone"] = clone["id"]

    res = await client.delete(
        f"/api/v1/content/publications/{clone['id']}", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    assert sorted(res.json()["publication_ids"]) == sorted(mat["pubs"].values())
    assert not await _exists(session, ContentPublication, clone["id"])
    await _assert_erased(session, mat, media_dir)


async def test_I_resend_clone_shared_link_with_touches_is_kept_off(
    client, session, owner, media_dir
):
    await _clean(session)
    mat = await _material(client, owner, session, media_dir, "clone_touch")
    original = mat["pubs"]["published"]
    clone = (await client.post(
        f"/api/v1/content/publications/{original}/resend", headers=bearer(owner["token"])
    )).json()
    mat["pubs"]["clone"] = clone["id"]
    shared = (await session.execute(
        select(ContentPublication.cta_share_link_id).where(ContentPublication.id == clone["id"])
    )).scalar_one()
    session.add(TouchEvent(share_link_id=shared, telegram_user_id=11, raw_payload="c"))
    await session.commit()

    res = await client.delete(
        f"/api/v1/content/items/{mat['item']}", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    await _assert_erased(session, mat, media_dir, kept_links=(shared,))
    assert await _count(session, TouchEvent) == 1
    assert await _count(session, ShareLink) == 1


async def test_I_media_file_already_missing(client, session, owner, media_dir):
    await _clean(session)
    mat = await _material(client, owner, session, media_dir, "missing", photos=2)
    os.remove(media_dir / mat["keys"][0])
    (media_dir / mat["keys"][1]).unlink()

    res = await client.delete(
        f"/api/v1/content/publications/{mat['pubs']['failed']}", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    await _assert_erased(session, mat, media_dir)


async def test_I_publication_with_translation_delete_via_publication_route(
    client, session, owner, media_dir
):
    await _clean(session)
    mat = await _material(client, owner, session, media_dir, "tr")
    row = await session.get(ContentPublication, mat["pubs"]["published"])
    assert row.translation_id == mat["translation"], "precondition"

    res = await client.delete(
        f"/api/v1/content/publications/{mat['pubs']['published']}",
        headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    await _assert_erased(session, mat, media_dir)


async def test_I_delete_while_a_translation_is_edited(
    client, session, owner, media_dir
):
    """Concurrently: upsert of the EN translation and the delete."""
    import asyncio

    await _clean(session)
    token = bearer(owner["token"])
    for n in range(4):
        mat = await _material(client, owner, session, media_dir, f"edit{n}")
        edit, delete = await asyncio.gather(
            client.post(
                f"/api/v1/content/items/{mat['item']}/translations",
                json={"language": "en", "title": "Edited", "body_text": CLEAN_TEXT},
                headers=token,
            ),
            client.delete(f"/api/v1/content/items/{mat['item']}", headers=token),
        )
        assert delete.status_code == 200, (n, delete.text)
        assert edit.status_code in (201, 404), (n, edit.status_code, edit.text)
        assert not await _exists(session, ContentItem, mat["item"])
        assert await _count(session, ContentTranslation) == 0
        assert await _count(session, ContentPublication) == 0
    for key in mat["keys"]:
        assert not (media_dir / key).exists()


async def test_I_storage_fault_after_the_commit_leaves_no_broken_rows(
    client, session, owner, media_dir, monkeypatch
):
    """INJECTED FAULT: the storage layer raises while the files are removed.
    D-050 fix: the database goes first, the files after the commit — so the
    delete succeeds, no row points at a missing file, and at most the file
    whose removal raised is left behind in storage."""
    await _clean(session)
    mat = await _material(client, owner, session, media_dir, "fault", photos=2)
    import app.services.media_storage as storage
    real_resolve = storage.resolve_media_path
    calls = {"n": 0}

    def flaky(file_key):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("storage exploded")
        return real_resolve(file_key)

    # the service imports the name lazily inside the function body
    monkeypatch.setattr(storage, "resolve_media_path", flaky)

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as raw:
        res = await raw.delete(
            f"/api/v1/content/items/{mat['item']}", headers=bearer(owner["token"])
        )
    assert calls["n"] == 2, "the fault was injected on the 2nd file"
    assert res.status_code == 200, res.text
    session.expire_all()
    rows_gone = (
        not await _exists(session, ContentItem, mat["item"])
        and await _count(session, ContentPublication) == 0
        and await _count(session, MediaAsset) == 0
    )
    assert rows_gone, "the erased material must not survive a storage fault"
    files_left = [(media_dir / key).exists() for key in mat["keys"]]
    # the first file was removed, the second one's removal raised
    assert files_left == [False, True], files_left


async def test_I_delete_racing_a_new_publication_request(
    client, session, owner, media_dir
):
    """Concurrently: «publish» on the material and «delete» of it. Neither
    request may end in a 5xx, and the result must be consistent: either the
    material survives with its new publication, or everything is gone."""
    import asyncio

    await _clean(session)
    token = bearer(owner["token"])
    outcomes = []
    for n in range(4):
        mat = await _material(client, owner, session, media_dir, f"race{n}")
        publish, delete = await asyncio.gather(
            client.post(
                "/api/v1/content/publications",
                json={"content_item_id": mat["item"], "channel_id": mat["channel"],
                      "mode": "auto", "cta_text": "Читать"},
                headers=token,
            ),
            client.delete(f"/api/v1/content/items/{mat['item']}", headers=token),
            return_exceptions=True,
        )
        def _code(res):
            return res.status_code if hasattr(res, "status_code") else f"5xx {type(res).__name__}"

        outcomes.append((_code(publish), _code(delete)))
        print("RACE publish/delete outcomes:", outcomes[-1])
        assert hasattr(delete, "status_code"), (
            "the DELETE request racing a publish request ended in an unhandled "
            f"{type(delete).__name__} (HTTP 500) — publish={outcomes[-1][0]}"
        )
        assert delete.status_code == 200, (n, outcomes[-1], delete.text)
        assert hasattr(publish, "status_code"), (
            "the publish request racing a DELETE ended in an unhandled "
            f"{type(publish).__name__} (HTTP 500) — delete={outcomes[-1][1]}"
        )
        assert publish.status_code in (201, 404, 422), (
            n, "the publish request racing the delete", publish.status_code, publish.text
        )
        assert not await _exists(session, ContentItem, mat["item"])
        assert await _count(session, ContentPublication) == 0
        for key in mat["keys"]:
            assert not (media_dir / key).exists()


async def test_I_publication_committed_after_the_lock_is_taken(
    client, session, session_factory, owner, media_dir
):
    """Deterministic emulation of the window between the service's SELECT
    ... FOR UPDATE of the publications and its first write: another request
    commits a new publication for the same material. With the FK rules
    enforced the material can no longer be deleted in this attempt."""
    from sqlalchemy.exc import IntegrityError

    await _clean(session)
    mat = await _material(client, owner, session, media_dir, "lockwin")
    token = bearer(owner["token"])
    real_execute = session.execute
    state = {"injected": False}

    async def racing_execute(statement, *args, **kwargs):
        result = await real_execute(statement, *args, **kwargs)
        if not state["injected"] and "content_publications" in str(statement).replace(
            "FOR UPDATE", ""
        ) and getattr(statement, "is_select", False):
            state["injected"] = True
            async with session_factory() as other:
                other.add(ContentPublication(
                    content_item_id=mat["item"], channel_id=mat["channel"],
                    mode="auto", status="approved",
                ))
                await other.commit()
        return result

    session.execute = racing_execute
    error = None
    try:
        await content_service.delete_content_item_everywhere(session, mat["item"])
    except IntegrityError as exc:
        error = exc
        await session.rollback()
    assert state["injected"], "precondition: the extra publication was committed"
    files_left = [(media_dir / key).exists() for key in mat["keys"]]
    rows_left = await _count(session, ContentPublication)
    print("LOCK-WINDOW: error =", type(error).__name__, "| files left:", files_left,
          "| publications left:", rows_left)
    if error is not None:
        # the delete failed: nothing may have been destroyed on the way
        assert rows_left == 7, "a failed delete must not remove publications"
        assert all(files_left), (
            "half-deleted state: the delete raised, DB rows stayed, "
            f"but stored files were already removed: {files_left}"
        )


# --- H: static reading of the admin UI -------------------------------------

FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "admin" / "src"


def test_H_no_retry_in_studio_and_preview_modal():
    for rel in ("app/studio/page.tsx", "components/PostPreviewModal.tsx"):
        src = (FRONTEND / rel).read_text(encoding="utf-8")
        assert "Повторить" not in src, rel
        assert not re.search(r"[\"'`]/retry|/retry[\"'`]|\"retry\"|'retry'", src), rel


def test_H_single_delete_control_per_row_and_confirm_dialog():
    src = (FRONTEND / "app/studio/page.tsx").read_text(encoding="utf-8")
    # exactly one DELETE call in the page and it targets the material route
    deletes = re.findall(r"method:\s*\"DELETE\"", src)
    assert deletes == ['method: "DELETE"']
    assert re.search(r"apiFetch\(\s*`/api/v1/content/items/\$\{id\}`,\s*\{ method: \"DELETE\" \}", src)
    # the control sits in the items table (one per material row) and is not
    # conditioned on any publication status
    row_block = src[src.index("{items.map((item) => {"):src.index("{preview && (")]
    assert row_block.count("setConfirmDelete(") == 1, "one delete trigger per row"
    assert row_block.count("✕") == 1, "exactly one ✕ control per material row"
    # the trigger needs BOTH permissions of the routes it can erase with
    # (content:manage for the material, content:publish for publications),
    # and is not conditioned on any publication status / count
    trigger = row_block[
        row_block.rindex("{canPublish && canManage && ("):row_block.index("setConfirmDelete(")
    ]
    assert "status" not in trigger and "pubs.length" not in trigger, trigger
    # the dialog names what is erased and that Telegram messages stay
    dialog = src[src.index("data-testid=\"delete-confirm\""):src.index("data-testid=\"delete-confirm\"") + 900]
    for phrase in ("переводы", "фото", "публикации", "уже размещённые", "Telegram"):
        assert phrase in dialog, phrase
    assert "останутся в канале" in dialog
    assert "Навсегда" in dialog and "Отменить удаление нельзя" in dialog


def test_H_list_refreshes_after_delete():
    src = (FRONTEND / "app/studio/page.tsx").read_text(encoding="utf-8")
    body = src[src.index("async function deleteItem("):src.index("async function act(")]
    assert 'method: "DELETE"' in body
    assert "await load();" in body and "await loadPublications();" in body
    # the preview modal offers no delete and no retry actions
    modal = (FRONTEND / "components/PostPreviewModal.tsx").read_text(encoding="utf-8")
    assert "DELETE" not in modal
    assert 'function doAction(action: "approve" | "deliver" | "reject")' in modal


async def test_meta_sqlite_fk_is_enforced_in_this_module(session_factory):
    """Meta: prove the module fixture enforces the FK rules this file relies on."""
    from sqlalchemy.exc import IntegrityError

    raised = False
    try:
        async with session_factory() as db:
            db.add(ContentPublication(
                content_item_id=987654, channel_id=987654, mode="auto", status="pending"
            ))
            await db.commit()
    except IntegrityError:
        raised = True
        await db.rollback()
    assert raised, "foreign keys are NOT enforced — the C / I results would be void"


async def test_meta_sqlite_fk_rejects_deleting_a_restricted_link(
    session, owner, client, media_dir
):
    """Meta: with FK on, deleting a link that has an expense is impossible
    at the DB level — so test_C really distinguishes delete from deactivate."""
    from sqlalchemy.exc import IntegrityError

    await _clean(session)
    link = ShareLink(code="QAFKMETA001", source="manual", referrer_type="user", is_active=True)
    session.add(link)
    await session.flush()
    session.add(CampaignExpense(
        share_link_id=link.id, amount=1, currency="USD",
        expense_date=datetime.date(2026, 12, 7),
    ))
    await session.commit()
    raised = False
    try:
        await session.delete(link)
        await session.commit()
    except IntegrityError:
        raised = True
        await session.rollback()
    assert raised
