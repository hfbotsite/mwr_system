"""D-050 (owner request 07.12.2026): «Удалить» works for every post,
approved and delivered ones included, and erases the material with all
its publications, translations, media rows and files. Kept on purpose:
the delivered Telegram messages, touch events and campaign expenses."""

from pathlib import Path
from sqlalchemy import delete, func, select




from app.models.content import (
    ContentItem,
    ContentPublication,
    ContentTranslation,
    MediaAsset,
)
from app.models.marketing import ShareLink, TouchEvent
from app.services.content import process_pending_publications
from app.services.media_storage import save_media_file

from conftest import PROTECTED, bearer, make_user
from tests.test_analytics_api import CLEAN_TEXT

ATTRIBUTION = "Материал подготовлен независимым дистрибьютором."


async def _count(session, model) -> int:
    return (
        await session.scalar(select(func.count()).select_from(model))
    ) or 0


async def _material(client, owner, tag, *, cta=None, photo=False, tmp=None):
    """(item id, [publication ids], translation id, media file key): a
    material with a translation, an optional photo and three publications
    — auto (approved), manual_review (pending) and one marked delivered."""
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": f"telegram_d050_{tag}", "chat_id": f"@{tag}"},
        headers=bearer(owner["token"]),
    )
    channel_id = channel.json()["id"]
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Пост D-050", "body_text": CLEAN_TEXT + " " + ATTRIBUTION},
        headers=bearer(owner["token"]),
    )
    item_id = item.json()["id"]
    translation = await client.post(
        f"/api/v1/content/items/{item_id}/translations",
        json={"language": "en", "title": "D-050 EN", "body_text": CLEAN_TEXT},
        headers=bearer(owner["token"]),
    )
    assert translation.status_code == 201, translation.text
    key = None
    if photo:
        key = save_media_file(item_id, "d050.jpg", b"jpeg-bytes")
        media = await client.post(
            f"/api/v1/content/items/{item_id}/media",
            json={"file_key": key, "rights_status": "confirmed"},
            headers=PROTECTED,
        )
        assert media.status_code == 201, media.text
    publications = []
    for mode in ("auto", "manual_review"):
        pub = await client.post(
            "/api/v1/content/publications",
            json={"content_item_id": item_id, "channel_id": channel_id,
                  "mode": mode, "cta_text": cta},
            headers=bearer(owner["token"]),
        )
        assert pub.status_code == 201, pub.text
        publications.append(pub.json()["id"])
    delivered = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item_id, "translation_id": translation.json()["id"],
              "channel_id": channel_id, "mode": "auto", "cta_text": cta},
        headers=bearer(owner["token"]),
    )
    assert delivered.status_code == 201, delivered.text
    publications.append(delivered.json()["id"])
    return item_id, publications, translation.json()["id"], key


async def _mark_delivered(session, publication_id: int) -> None:
    row = await session.get(ContentPublication, publication_id)
    row.status = "published"
    row.published_message_id = "42"
    await session.commit()


async def _erase(session) -> None:
    """The test database is shared: start from clean content tables."""
    for model in (ContentPublication, ContentTranslation, MediaAsset,
                  ContentItem, TouchEvent):
        await session.execute(delete(model))
    await session.commit()


async def test_delete_erases_the_material_with_every_publication(
    client, session, session_factory, monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    await _erase(session)
    owner = await make_user(client, "owner-d050@example.com", role_codes=["owner"])
    item_id, publications, translation_id, key = await _material(
        client, owner, "full", cta="Подробнее", photo=True, tmp=tmp_path
    )
    await _mark_delivered(session, publications[2])
    link_ids = [
        (await session.get(ContentPublication, pub_id)).cta_share_link_id
        for pub_id in publications
    ]
    assert all(link_ids), "precondition: every publication has a campaign link"
    link_id = link_ids[0]
    stored: Path = tmp_path / key
    assert stored.is_file(), "precondition: the photo is stored"
    before = {
        ContentPublication: await _count(session, ContentPublication),
        ContentTranslation: await _count(session, ContentTranslation),
        MediaAsset: await _count(session, MediaAsset),
        ContentItem: await _count(session, ContentItem),
        ShareLink: await _count(session, ShareLink),
    }
    assert before[ContentPublication] == 3

    res = await client.delete(
        f"/api/v1/content/items/{item_id}", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["deleted"] == item_id
    assert sorted(body["publication_ids"]) == sorted(publications)

    gone = (
        await session.get(ContentItem, item_id) is None
        and await session.get(ContentTranslation, translation_id) is None
        and all(
            [await session.get(ContentPublication, pub_id) is None
             for pub_id in publications]
        )
        and await session.get(ShareLink, link_id) is None
    )
    assert gone, "the material, its publications and its link must be gone"
    after = {
        model: await _count(session, model) for model in before
    }
    assert after[ContentPublication] == 0
    assert after[ContentTranslation] == 0
    assert after[MediaAsset] == 0
    assert after[ContentItem] == 0
    assert after[ShareLink] == before[ShareLink] - len(link_ids)
    assert all(
        [await session.get(ShareLink, lid) is None for lid in link_ids]
    ), "the campaign links of every publication must be gone"
    assert not stored.exists(), "the stored photo file must be removed"
    listing = await client.get("/api/v1/content/publications", headers=bearer(owner["token"]))
    assert listing.json()["items"] == []
    outcome = await process_pending_publications(
        type("NoBot", (), {"send_message": _never})(), session_factory
    )
    assert outcome == {"delivered": 0, "failed": 0}


async def _never(*args, **kwargs):  # pragma: no cover
    raise AssertionError("nothing is left to deliver")


async def test_deleting_one_publication_erases_the_whole_material(
    client, session
) -> None:
    """Any of the material's publications deletes it with ALL of them."""
    await _erase(session)
    owner = await make_user(client, "owner-d050b@example.com", role_codes=["owner"])
    item_id, publications, _, _ = await _material(client, owner, "any")
    await _mark_delivered(session, publications[2])

    res = await client.delete(
        f"/api/v1/content/publications/{publications[0]}",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 200, res.text
    assert res.json()["deleted"] == item_id
    assert sorted(res.json()["publication_ids"]) == sorted(publications)
    assert await session.get(ContentItem, item_id) is None
    assert await _count(session, ContentPublication) == 0


async def test_delete_is_gone_on_the_second_call_and_for_an_unknown_id(
    client, session
) -> None:
    await _erase(session)
    owner = await make_user(client, "owner-d050c@example.com", role_codes=["owner"])
    item_id, publications, _, _ = await _material(client, owner, "twice")

    assert (
        await client.delete(
            f"/api/v1/content/items/{item_id}", headers=bearer(owner["token"])
        )
    ).status_code == 200
    again = await client.delete(
        f"/api/v1/content/items/{item_id}", headers=bearer(owner["token"])
    )
    assert again.status_code == 404
    assert (
        await client.delete(
            f"/api/v1/content/publications/{publications[1]}",
            headers=bearer(owner["token"]),
        )
    ).status_code == 404


async def test_a_link_with_touches_is_kept_deactivated(
    client, session
) -> None:
    """Touches describe leads, not the post: they stay, and the link they
    point at stays too — switched off."""
    await _erase(session)
    owner = await make_user(client, "owner-d050d@example.com", role_codes=["owner"])
    item_id, publications, _, _ = await _material(client, owner, "touch", cta="Читать")
    link_id = (await session.get(ContentPublication, publications[0])).cta_share_link_id
    session.add(TouchEvent(share_link_id=link_id, telegram_user_id=7, raw_payload="s"))
    await session.commit()

    res = await client.delete(
        f"/api/v1/content/items/{item_id}", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    link = await session.get(ShareLink, link_id)
    assert link is not None, "a link with touches is kept"
    assert link.is_active is False, "…and switched off"
    touches = await _count(session, TouchEvent)
    assert touches == 1
    kept_id = (await session.execute(select(TouchEvent.share_link_id))).scalar_one()
    assert kept_id == link_id


async def test_a_link_with_expenses_is_kept_deactivated(
    client, session
) -> None:
    """Campaign expenses are money facts (D-013: never deleted)."""
    from app.models.content import CampaignExpense
    import datetime

    await _erase(session)
    owner = await make_user(client, "owner-d050e@example.com", role_codes=["owner"])
    item_id, publications, _, _ = await _material(client, owner, "money", cta="Читать")
    link_id = (await session.get(ContentPublication, publications[0])).cta_share_link_id
    session.add(CampaignExpense(
        share_link_id=link_id, amount=10, currency="USD",
        expense_date=datetime.date(2026, 12, 7),
    ))
    await session.commit()

    res = await client.delete(
        f"/api/v1/content/items/{item_id}", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    link = await session.get(ShareLink, link_id)
    assert link is not None and link.is_active is False
    assert await _count(session, CampaignExpense) == 1


async def test_other_materials_are_untouched(
    client, session, monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    await _erase(session)
    owner = await make_user(client, "owner-d050f@example.com", role_codes=["owner"])
    victim_id, victim_pubs, _, _ = await _material(client, owner, "victim", cta="A")
    keeper_id, keeper_pubs, keeper_translation, _ = await _material(
        client, owner, "keeper", cta="B"
    )
    keeper_link = (
        await session.get(ContentPublication, keeper_pubs[0])
    ).cta_share_link_id
    victim_link = (
        await session.get(ContentPublication, victim_pubs[0])
    ).cta_share_link_id
    assert keeper_link != victim_link

    res = await client.delete(
        f"/api/v1/content/items/{victim_id}", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    assert sorted(res.json()["publication_ids"]) == sorted(victim_pubs)
    intact = (
        await session.get(ContentItem, keeper_id) is not None
        and await session.get(ContentTranslation, keeper_translation) is not None
        and all(
            [await session.get(ContentPublication, pub_id) is not None
             for pub_id in keeper_pubs]
        )
        and (await session.get(ShareLink, keeper_link)).is_active is True
    )
    assert intact, "another material must not be touched"
    assert await _count(session, ContentPublication) == 3


async def test_material_without_publications_is_deleted(
    client, session, monkeypatch, tmp_path
) -> None:
    """The old case still works: translations and photo go with the item."""
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path))
    await _erase(session)
    owner = await make_user(client, "owner-d050g@example.com", role_codes=["owner"])
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Черновик", "body_text": CLEAN_TEXT},
        headers=bearer(owner["token"]),
    )
    item_id = item.json()["id"]
    translation = await client.post(
        f"/api/v1/content/items/{item_id}/translations",
        json={"language": "en", "title": "Draft EN", "body_text": CLEAN_TEXT},
        headers=bearer(owner["token"]),
    )
    key = save_media_file(item_id, "draft.jpg", b"jpeg")
    media = await client.post(
        f"/api/v1/content/items/{item_id}/media",
        json={"file_key": key, "rights_status": "confirmed"},
        headers=PROTECTED,
    )
    assert media.status_code == 201

    res = await client.delete(
        f"/api/v1/content/items/{item_id}", headers=bearer(owner["token"])
    )
    assert res.status_code == 200, res.text
    assert res.json() == {"deleted": item_id, "publication_ids": []}
    gone = (
        await session.get(ContentItem, item_id) is None
        and await session.get(ContentTranslation, translation.json()["id"]) is None
        and await _count(session, MediaAsset) == 0
        and not (tmp_path / key).exists()
    )
    assert gone


async def test_retry_route_is_gone(client, session) -> None:
    """D-050: «Повторить» and its endpoint are removed."""
    await _erase(session)
    owner = await make_user(client, "owner-d050h@example.com", role_codes=["owner"])
    item_id, publications, _, _ = await _material(client, owner, "noretry")
    res = await client.post(
        f"/api/v1/content/publications/{publications[0]}/retry",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 404
    assert await session.get(ContentItem, item_id) is not None
