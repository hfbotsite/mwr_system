"""Content Intelligence API tests (MVP-008): sources/items/media/channels/
publications + permissions (content:read/manage/publish — RBAC v6)."""

import httpx
import pytest

from conftest import PROTECTED, bearer, make_user


async def make_content_manager(client: httpx.AsyncClient, email: str) -> dict:
    return await make_user(client, email, role_codes=["content_manager"])


async def test_sources_crud_and_permissions(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-cs@example.com", role_codes=["owner"])
    cm = await make_content_manager(client, "cm-cs@example.com")
    partner = await make_user(client, "p-cs@example.com", role_codes=["partner"])

    create = await client.post(
        "/api/v1/content/sources",
        json={"code": "rss-main", "name": "Main feed", "kind": "rss",
              "url": "https://example.com/feed", "language": "ru"},
        headers=bearer(cm["token"]),
    )
    assert create.status_code == 201
    assert create.json()["is_active"] is True
    dup = await client.post(
        "/api/v1/content/sources",
        json={"code": "rss-main", "name": "Dup", "kind": "rss", "url": "x"},
        headers=bearer(cm["token"]),
    )
    assert dup.status_code == 409
    assert (
        await client.post(
            "/api/v1/content/sources",
            json={"code": "rss-x", "name": "X", "kind": "rss", "url": "x"},
            headers=bearer(partner["token"]),
        )
    ).status_code == 403
    assert (
        await client.post(
            "/api/v1/content/sources",
            json={"code": "rss-o", "name": "O", "kind": "rss", "url": "x"},
            headers=bearer(owner["token"]),
        )
    ).status_code == 201
    assert (
        await client.get("/api/v1/content/sources", headers=bearer(cm["token"]))
    ).status_code == 200
    patch = await client.patch(
        "/api/v1/content/sources/1", json={"is_active": False},
        headers=bearer(cm["token"]),
    )
    assert patch.status_code == 200 and patch.json()["is_active"] is False
    bad_patch = await client.patch(
        "/api/v1/content/sources/1", json={"name": None}, headers=bearer(cm["token"])
    )
    assert bad_patch.status_code == 422


async def test_ingest_endpoint_uses_injected_fetcher(
    client: httpx.AsyncClient, monkeypatch
) -> None:
    cm = await make_content_manager(client, "cm-ing@example.com")
    await client.post(
        "/api/v1/content/sources",
        json={"code": "rss-ing", "name": "Ingest feed", "kind": "rss",
              "url": "https://example.com/feed"},
        headers=bearer(cm["token"]),
    )

    async def fake_fetcher(url: str):
        return [
            {"title": "Item A", "url": "https://example.com/a", "body": "a"},
            {"title": "Item B", "url": "https://example.com/b", "body": "b"},
        ]

    monkeypatch.setattr("app.api.v1.content.default_rss_fetcher", fake_fetcher)
    resp = await client.post(
        "/api/v1/content/pipeline/ingest", json={}, headers=bearer(cm["token"])
    )
    assert resp.status_code == 200
    assert resp.json()["sources"][0]["created"] == 2
    items = await client.get("/api/v1/content/items", headers=bearer(cm["token"]))
    assert items.json()["total"] == 2
    # partner has no content:manage → 403
    partner = await make_user(client, "p-ing@example.com", role_codes=["partner"])
    assert (
        await client.post("/api/v1/content/pipeline/ingest", json={}, headers=bearer(partner["token"]))
    ).status_code == 403


async def test_items_manual_create_classify(client: httpx.AsyncClient) -> None:
    cm = await make_content_manager(client, "cm-it@example.com")
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Лучшие отели сезона", "body_text": "Отели и курорты для отпуска",
              "language": "ru"},
        headers=bearer(cm["token"]),
    )
    assert item.status_code == 201
    item_id = item.json()["id"]
    classify = await client.post(
        f"/api/v1/content/items/{item_id}/classify", json={},
        headers=bearer(cm["token"]),
    )
    assert classify.status_code == 200
    # D-035 Этап D: channel categories first — hotels instead of coarse travel
    assert classify.json()["topic"] == "hotels"
    assert classify.json()["status"] == "classified"
    assert (
        await client.get(f"/api/v1/content/items/{item_id}", headers=bearer(cm["token"]))
    ).status_code == 200
    assert (
        await client.get("/api/v1/content/items/999999", headers=bearer(cm["token"]))
    ).status_code == 404
    analyst = await make_user(client, "a-it@example.com", role_codes=["analyst"])
    assert (
        await client.get("/api/v1/content/items", headers=bearer(analyst["token"]))
    ).status_code == 403


async def test_translations_upsert_and_list(client: httpx.AsyncClient) -> None:
    cm = await make_content_manager(client, "cm-tr@example.com")
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "T", "body_text": "B"}, headers=bearer(cm["token"]),
    )
    item_id = item.json()["id"]
    first = await client.post(
        f"/api/v1/content/items/{item_id}/translations",
        json={"language": "en", "title": "EN title", "body_text": "EN body"},
        headers=bearer(cm["token"]),
    )
    assert first.status_code == 201
    second = await client.post(
        f"/api/v1/content/items/{item_id}/translations",
        json={"language": "en", "title": "EN title v2", "body_text": "EN body v2"},
        headers=bearer(cm["token"]),
    )
    assert second.status_code == 201
    listed = await client.get(
        f"/api/v1/content/items/{item_id}/translations", headers=bearer(cm["token"])
    )
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["title"] == "EN title v2"


async def test_media_rights_registry(client: httpx.AsyncClient) -> None:
    cm = await make_content_manager(client, "cm-md@example.com")
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "M", "body_text": "B"}, headers=bearer(cm["token"]),
    )
    item_id = item.json()["id"]
    asset = await client.post(
        f"/api/v1/content/items/{item_id}/media",
        json={"file_key": "s3://media/1.jpg"},
        headers=bearer(cm["token"]),
    )
    assert asset.status_code == 201 and asset.json()["rights_status"] == "unknown"
    confirm = await client.patch(
        f"/api/v1/media/{asset.json()['id']}",
        json={"rights_status": "confirmed", "rights_note": "licensed"},
        headers=bearer(cm["token"]),
    )
    assert confirm.status_code == 200 and confirm.json()["rights_status"] == "confirmed"
    listed = await client.get(
        "/api/v1/media/assets", params={"content_item_id": item_id},
        headers=bearer(cm["token"]),
    )
    assert listed.status_code == 200 and len(listed.json()) == 1
    bad = await client.patch(
        f"/api/v1/media/{asset.json()['id']}", json={"rights_status": "maybe"},
        headers=bearer(cm["token"]),
    )
    assert bad.status_code == 422


async def test_channels_and_publications_flow(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-pub@example.com", role_codes=["owner"])
    cm = await make_content_manager(client, "cm-pub@example.com")
    partner = await make_user(client, "p-pub@example.com", role_codes=["partner"])

    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "telegram_ru", "chat_id": "@tgi_ru", "language": "ru"},
        headers=bearer(owner["token"]),
    )
    assert channel.status_code == 201
    dup = await client.post(
        "/api/v1/content/channels",
        json={"code": "telegram_ru", "chat_id": "@x"},
        headers=bearer(owner["token"]),
    )
    assert dup.status_code == 409

    item = await client.post(
        "/api/v1/content/items",
        json={
            "title": "Направления месяца",
            "body_text": "Обзор направлений. Материал подготовлен независимым дистрибьютором.",
            "language": "ru",
        },
        headers=bearer(cm["token"]),
    )
    item_id = item.json()["id"]
    channel_id = channel.json()["id"]

    auto = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "channel_id": channel_id, "mode": "auto"},
        headers=bearer(cm["token"]),
    )
    assert auto.status_code == 201 and auto.json()["status"] == "approved"

    claims_item = await client.post(
        "/api/v1/content/items",
        json={
            "title": "Гарантированный доход",
            "body_text": "Гарантированный доход на отпуске. независимый дистрибьютор",
        },
        headers=bearer(cm["token"]),
    )
    blocked = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": claims_item.json()["id"], "channel_id": channel_id,
              "mode": "auto"},
        headers=bearer(cm["token"]),
    )
    assert blocked.status_code == 201 and blocked.json()["status"] == "blocked"
    assert "income claims" in blocked.json()["blocked_reason"]

    manual = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": claims_item.json()["id"], "channel_id": channel_id,
              "mode": "manual_review"},
        headers=bearer(cm["token"]),
    )
    assert manual.status_code == 201 and manual.json()["status"] == "pending"
    manual_id = manual.json()["id"]

    approved = await client.post(
        f"/api/v1/content/publications/{manual_id}/approve",
        headers=bearer(owner["token"]),
    )
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    approve_again = await client.post(
        f"/api/v1/content/publications/{manual_id}/approve",
        headers=bearer(owner["token"]),
    )
    assert approve_again.status_code == 404

    pending = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "channel_id": channel_id,
              "mode": "conditional"},
        headers=bearer(cm["token"]),
    )
    pending_id = pending.json()["id"]
    rejected = await client.post(
        f"/api/v1/content/publications/{pending_id}/reject",
        headers=bearer(owner["token"]),
    )
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"

    listed = await client.get(
        "/api/v1/content/publications", params={"status": "approved"},
        headers=bearer(cm["token"]),
    )
    assert listed.status_code == 200 and listed.json()["total"] >= 1
    assert (
        await client.post(
            "/api/v1/content/publications",
            json={"content_item_id": item_id, "channel_id": channel_id, "mode": "auto"},
            headers=bearer(partner["token"]),
        )
    ).status_code == 403


async def test_content_requires_auth(client: httpx.AsyncClient) -> None:
    assert (
        await client.get("/api/v1/content/sources")
    ).status_code == 401
    assert (
        await client.get("/api/v1/content/items")
    ).status_code == 401
    assert (
        await client.get("/api/v1/content/publications")
    ).status_code == 401


async def test_media_upload_validation_happy_path_and_permissions(
    client: httpx.AsyncClient, monkeypatch, tmp_path
) -> None:
    """POST /content/items/{id}/media/upload (MVP-013): content-type /
    extension / permission / magic-byte checks; happy path stores the file
    and creates a confirmed-rights MediaAsset."""
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    cm = await make_content_manager(client, "cm-mu@example.com")
    partner = await make_user(client, "p-mu@example.com", role_codes=["partner"])
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Пост с фото", "body_text": "Материал независимого дистрибьютора",
              "language": "ru"},
        headers=bearer(cm["token"]),
    )
    assert item.status_code == 201
    item_id = item.json()["id"]

    # Partner has no content:manage → 403.
    denied = await client.post(
        f"/api/v1/content/items/{item_id}/media/upload",
        files={"file": ("post.jpg", b"x", "image/jpeg")},
        headers=bearer(partner["token"]),
    )
    assert denied.status_code == 403

    # Unsupported content type / extension → 422.
    bad_type = await client.post(
        f"/api/v1/content/items/{item_id}/media/upload",
        files={"file": ("post.gif", b"GIF8", "image/gif")},
        headers=bearer(cm["token"]),
    )
    assert bad_type.status_code == 422
    bad_ext = await client.post(
        f"/api/v1/content/items/{item_id}/media/upload",
        files={"file": ("post.exe", b"MZ", "image/jpeg")},
        headers=bearer(cm["token"]),
    )
    assert bad_ext.status_code == 422

    # Non-image bytes under a valid declared type/extension → 422
    # (magic-byte sniffing — content_type/filename are client-declared).
    bad_magic = await client.post(
        f"/api/v1/content/items/{item_id}/media/upload",
        files={"file": ("post.jpg", b"not-an-image", "image/jpeg")},
        headers=bearer(cm["token"]),
    )
    assert bad_magic.status_code == 422

    # Over the 10 MiB size cap → 422.
    oversize = await client.post(
        f"/api/v1/content/items/{item_id}/media/upload",
        files={"file": ("post.jpg", b"\xff\xd8\xff" + b"\x00" * (10 * 1024 * 1024), "image/jpeg")},
        headers=bearer(cm["token"]),
    )
    assert oversize.status_code == 422

    # Happy path: stored on disk, MediaAsset created with confirmed rights.
    ok = await client.post(
        f"/api/v1/content/items/{item_id}/media/upload",
        files={"file": ("post.jpg", b"\xff\xd8\xff\xe0" + b"payload", "image/jpeg")},
        headers=bearer(cm["token"]),
    )
    assert ok.status_code == 201
    body = ok.json()
    assert body["rights_status"] == "confirmed"
    stored = tmp_path / body["file_key"]
    assert stored.is_file() and stored.read_bytes() == b"\xff\xd8\xff\xe0" + b"payload"

    listed = await client.get("/api/v1/media/assets", headers=bearer(cm["token"]))
    assert listed.status_code == 200
    assert any(a["id"] == body["id"] for a in listed.json())

    # Unknown item → 404 (item existence is validated before storage).
    missing = await client.post(
        "/api/v1/content/items/999999/media/upload",
        files={"file": ("post.jpg", b"x", "image/jpeg")},
        headers=bearer(cm["token"]),
    )
    assert missing.status_code == 404


async def test_media_upload_caps_at_ten_photos(
    client: httpx.AsyncClient, monkeypatch, tmp_path
) -> None:
    """MVP-014: at most MAX_PHOTOS_PER_POST (=10) assets per content item —
    the 11th upload is rejected with 422 (Telegram media-group limit)."""
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    cm = await make_content_manager(client, "cm-cap@example.com")
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Пост с 10 фото", "body_text": "Материал независимого дистрибьютора",
              "language": "ru"},
        headers=bearer(cm["token"]),
    )
    assert item.status_code == 201
    item_id = item.json()["id"]
    for i in range(10):
        r = await client.post(
            f"/api/v1/content/items/{item_id}/media/upload",
            files={"file": (f"p{i}.jpg", b"\xff\xd8\xff\xe0", "image/jpeg")},
            headers=bearer(cm["token"]),
        )
        assert r.status_code == 201, (i, r.text)
    overflow = await client.post(
        f"/api/v1/content/items/{item_id}/media/upload",
        files={"file": ("p10.jpg", b"\xff\xd8\xff\xe0", "image/jpeg")},
        headers=bearer(cm["token"]),
    )
    assert overflow.status_code == 422
    assert "max 10" in overflow.json()["detail"]


async def test_media_upload_cap_ignores_denied_assets(
    client: httpx.AsyncClient, monkeypatch, tmp_path
) -> None:
    """The cap counts ACTIVE (non-denied) assets: deny a broken photo →
    its quota slot is freed for the replacement upload (documented
    recovery path, D-028)."""
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    cm = await make_content_manager(client, "cm-deny@example.com")
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Замена битого фото", "body_text": "Материал независимого дистрибьютора",
              "language": "ru"},
        headers=bearer(cm["token"]),
    )
    assert item.status_code == 201
    item_id = item.json()["id"]
    ids = []
    for i in range(10):
        r = await client.post(
            f"/api/v1/content/items/{item_id}/media/upload",
            files={"file": (f"p{i}.jpg", b"\xff\xd8\xff\xe0", "image/jpeg")},
            headers=bearer(cm["token"]),
        )
        assert r.status_code == 201, (i, r.text)
        ids.append(r.json()["id"])

    # Full quota: the 11th upload is rejected...
    overflow = await client.post(
        f"/api/v1/content/items/{item_id}/media/upload",
        files={"file": ("p10.jpg", b"\xff\xd8\xff\xe0", "image/jpeg")},
        headers=bearer(cm["token"]),
    )
    assert overflow.status_code == 422

    # ...but denying a broken asset frees its slot → replacement works.
    for asset_id in ids[:3]:
        patch = await client.patch(
            f"/api/v1/media/{asset_id}",
            json={"rights_status": "denied"},
            headers=bearer(cm["token"]),
        )
        assert patch.status_code == 200, patch.text
    replacement = await client.post(
        f"/api/v1/content/items/{item_id}/media/upload",
        files={"file": ("fixed.jpg", b"\xff\xd8\xff\xe0", "image/jpeg")},
        headers=bearer(cm["token"]),
    )
    assert replacement.status_code == 201


async def test_channel_window_patch(client: httpx.AsyncClient) -> None:
    """MVP-016: PATCH /content/channels/{id} sets the daily delivery window
    (content:manage; both bounds together, from < to; 404 unknown id)."""
    cm = await make_content_manager(client, "cm-win@example.com")
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "telegram_win", "chat_id": "@win"},
        headers=bearer(cm["token"]),
    )
    assert channel.status_code == 201
    channel_id = channel.json()["id"]
    # Default: round-the-clock (no window).
    assert channel.json()["publish_from"] is None

    partner = await make_user(client, "p-win@example.com", role_codes=["partner"])
    denied = await client.patch(
        f"/api/v1/content/channels/{channel_id}",
        json={"publish_from": "09:00:00", "publish_to": "18:00:00"},
        headers=bearer(partner["token"]),
    )
    assert denied.status_code == 403

    ok = await client.patch(
        f"/api/v1/content/channels/{channel_id}",
        json={"publish_from": "09:00:00", "publish_to": "18:00:00"},
        headers=bearer(cm["token"]),
    )
    assert ok.status_code == 200
    assert ok.json()["publish_from"] == "09:00:00"
    assert ok.json()["publish_to"] == "18:00:00"

    # Only one bound → 422 (schema requires both together).
    half = await client.patch(
        f"/api/v1/content/channels/{channel_id}",
        json={"publish_from": "09:00:00", "publish_to": "09:00:00"},
        headers=bearer(cm["token"]),
    )
    assert half.status_code == 422  # from == to rejected

    missing = await client.patch(
        "/api/v1/content/channels/999999",
        json={"publish_from": "09:00:00", "publish_to": "18:00:00"},
        headers=bearer(cm["token"]),
    )
    assert missing.status_code == 404


async def test_media_file_serving(client, monkeypatch, tmp_path) -> None:
    """GET /content/media/{id}/file streams the stored image (auth
    content:read) — used by the Studio Telegram-post preview."""
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    cm = await make_content_manager(client, "cm-mf@example.com")
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Превью", "body_text": "Текст независимого дистрибьютора",
              "language": "ru"},
        headers=bearer(cm["token"]),
    )
    item_id = item.json()["id"]
    up = await client.post(
        f"/api/v1/content/items/{item_id}/media/upload",
        files={"file": ("p.png", b"\x89PNG\r\n\x1a\nrest", "image/png")},
        headers=bearer(cm["token"]),
    )
    media_id = up.json()["id"]
    served = await client.get(
        f"/api/v1/content/media/{media_id}/file", headers=bearer(cm["token"])
    )
    assert served.status_code == 200
    assert served.headers["content-type"] == "image/png"
    assert served.content == b"\x89PNG\r\n\x1a\nrest"
    assert (
        await client.get(f"/api/v1/content/media/{media_id}/file")
    ).status_code == 401


async def test_publication_delete(client: httpx.AsyncClient, session) -> None:
    """Owner request: non-published publications can be deleted from the DB;
    published ones stay as append-only audit."""
    from sqlalchemy import select

    from app.models.content import ContentPublication

    cm = await make_user(client, "cm-del@example.com", role_codes=["content_manager"])
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Обзор направления",
              "body_text": "Текст независимого дистрибьютора MWR Life.",
              "language": "ru"},
        headers=bearer(cm["token"]),
    )
    item_id = item.json()["id"]
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "telegram_del", "chat_id": "@del"},
        headers=bearer(cm["token"]),
    )
    channel_id = channel.json()["id"]

    async def mkpub():
        r = await client.post(
            "/api/v1/content/publications",
            json={"content_item_id": item_id, "channel_id": channel_id,
                  "mode": "manual_review"},
            headers=bearer(cm["token"]),
        )
        return r.json()["id"]

    pub1_id = await mkpub()
    await client.post(
        f"/api/v1/content/publications/{pub1_id}/approve",
        headers=bearer(cm["token"]),
    )
    # emulate a delivered post: status -> published (as the bot loop does)
    row = (
        await session.execute(
            select(ContentPublication).where(ContentPublication.id == pub1_id)
        )
    ).scalar_one()
    row.status = "published"
    await session.commit()

    pub2_id = await mkpub()

    forbidden = await client.delete(
        f"/api/v1/content/publications/{pub1_id}", headers=bearer(cm["token"])
    )
    assert forbidden.status_code == 409  # published: audit stays

    ok = await client.delete(
        f"/api/v1/content/publications/{pub2_id}", headers=bearer(cm["token"])
    )
    assert ok.status_code == 200
    lst = await client.get(
        "/api/v1/content/publications", headers=bearer(cm["token"])
    )
    assert all(p["id"] != pub2_id for p in lst.json()["items"])


async def test_content_item_delete(client: httpx.AsyncClient, session) -> None:
    """Owner request: a material with no publications can be deleted with
    all its info (translations + media). Materials with publications are
    protected (409)."""
    from sqlalchemy import select

    from app.models.content import ContentTranslation

    cm = await make_user(client, "cm-di@example.com", role_codes=["content_manager"])
    partner = await make_user(client, "p-di@example.com", role_codes=["partner"])
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Обзор направления",
              "body_text": "Текст независимого дистрибьютора MWR Life.",
              "language": "ru"},
        headers=bearer(cm["token"]),
    )
    item_id = item.json()["id"]
    await client.post(
        f"/api/v1/content/items/{item_id}/translations",
        json={"language": "en", "title": "Overview",
              "body_text": "Text independent distributor MWR Life."},
        headers=bearer(cm["token"]),
    )
    up = await client.post(
        f"/api/v1/content/items/{item_id}/media/upload",
        files={"file": ("p.png", b"\x89PNG\r\n\x1a\nrest", "image/png")},
        headers=bearer(cm["token"]),
    )
    assert up.status_code == 201

    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "telegram_di", "chat_id": "@di"},
        headers=bearer(cm["token"]),
    )
    pub = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "channel_id": channel.json()["id"],
              "mode": "manual_review"},
        headers=bearer(cm["token"]),
    )
    pub_id = pub.json()["id"]

    protected = await client.delete(
        f"/api/v1/content/items/{item_id}", headers=bearer(cm["token"])
    )
    assert protected.status_code == 409

    await client.delete(
        f"/api/v1/content/publications/{pub_id}", headers=bearer(cm["token"])
    )
    partner_denied = await client.delete(
        f"/api/v1/content/items/{item_id}", headers=bearer(partner["token"])
    )
    assert partner_denied.status_code == 403

    ok = await client.delete(
        f"/api/v1/content/items/{item_id}", headers=bearer(cm["token"])
    )
    assert ok.status_code == 200
    gone = await client.get(
        f"/api/v1/content/items/{item_id}", headers=bearer(cm["token"])
    )
    assert gone.status_code == 404
    tr_rows = (
        await session.execute(
            select(ContentTranslation).where(
                ContentTranslation.content_item_id == item_id
            )
        )
    ).scalars().all()
    assert tr_rows == []


async def test_publication_cta_roundtrip_and_returns(
    client: httpx.AsyncClient, session
) -> None:
    """CTA (D-035 Этап C): PublicationIn.cta_text is stored, a campaign
    ShareLink is created, and list_publications reports cta_returns from
    TouchEvents through that link."""
    from sqlalchemy import select as sa_select

    from app.models.marketing import ShareLink, TouchEvent

    cm = await make_content_manager(client, "cm-cta@example.com")
    item = await client.post(
        "/api/v1/content/items",
        json={
            "title": "CTA пост",
            "body_text": "Отдых с историей. Материал подготовлен независимым дистрибьютором.",
            "language": "ru",
        },
        headers=bearer(cm["token"]),
    )
    item_id = item.json()["id"]
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "tg_cta", "chat_id": "@tgi_cta", "language": "ru"},
        headers=bearer(cm["token"]),
    )
    channel_id = channel.json()["id"]

    created = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "channel_id": channel_id,
              "mode": "auto", "cta_text": "Подробности в боте"},
        headers=bearer(cm["token"]),
    )
    assert created.status_code == 201
    body = created.json()
    assert body["cta_text"] == "Подробности в боте"
    assert body["cta_returns"] == 0

    link = (
        await session.execute(
            sa_select(ShareLink).where(ShareLink.campaign == f"content-{item_id}")
        )
    ).scalar_one()
    assert link.source == "publication" and link.language == "ru"
    for tg in (101, 202):
        session.add(TouchEvent(
            share_link_id=link.id, telegram_user_id=tg,
            raw_payload=f"start={link.code}", source="publication",
        ))
    await session.commit()

    listed = await client.get(
        "/api/v1/content/publications", headers=bearer(cm["token"])
    )
    assert listed.status_code == 200
    row = next(
        r for r in listed.json()["items"] if r["id"] == body["id"]
    )
    assert row["cta_text"] == "Подробности в боте" and row["cta_returns"] == 2

    # publication WITHOUT cta stays untouched
    plain = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "channel_id": channel_id, "mode": "auto"},
        headers=bearer(cm["token"]),
    )
    assert plain.status_code == 201
    pbody = plain.json()
    assert pbody["cta_text"] is None and pbody["cta_returns"] == 0

    # cta_text longer than 120 chars is rejected by validation
    too_long = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "channel_id": channel_id,
              "mode": "auto", "cta_text": "x" * 121},
        headers=bearer(cm["token"]),
    )
    assert too_long.status_code == 422
