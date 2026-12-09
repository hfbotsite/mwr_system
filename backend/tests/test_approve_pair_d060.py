"""D-060 (owner decision 08.12.2026): one click approves the RU post and its EN version."""

from app.models.content import ContentPublication
from app.services.content import approved_text_hash
from conftest import PROTECTED, bearer, make_user
from tests.test_analytics_api import CLEAN_TEXT

ATTRIBUTION = "\n\nМатериал подготовлен независимым дистрибьютором."


async def _pair(client, owner, tag: str, en_body: str) -> tuple[int, int, int]:
    """(item id, RU publication id, EN publication id), both pending."""
    ru = await client.post(
        "/api/v1/content/channels",
        json={"code": f"telegram_d060_ru_{tag}", "chat_id": f"@d060ru{tag}",
              "language": "ru"},
        headers=bearer(owner["token"]),
    )
    en = await client.post(
        "/api/v1/content/channels",
        json={"code": f"telegram_d060_en_{tag}", "chat_id": f"@d060en{tag}",
              "language": "en"},
        headers=bearer(owner["token"]),
    )
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Пост", "body_text": CLEAN_TEXT + ATTRIBUTION},
        headers=bearer(owner["token"]),
    )
    item_id = item.json()["id"]
    translation = await client.post(
        f"/api/v1/content/items/{item_id}/translations",
        json={"language": "en", "title": "Post", "body_text": en_body},
        headers=bearer(owner["token"]),
    )
    pubs = []
    for channel, extra in ((ru, {}), (en, {"translation_id": translation.json()["id"]})):
        pub = await client.post(
            "/api/v1/content/publications",
            json={"content_item_id": item_id, "channel_id": channel.json()["id"],
                  "mode": "manual_review", **extra},
            headers=bearer(owner["token"]),
        )
        assert pub.status_code == 201, pub.text
        pubs.append(pub.json()["id"])
    return item_id, pubs[0], pubs[1]


async def test_one_click_approves_both_or_neither(client, session) -> None:
    owner = await make_user(client, "owner-d060@example.com", role_codes=["owner"])
    partner = await make_user(client, "partner-d060@example.com", role_codes=["partner"])
    item_id, ru_id, en_id = await _pair(client, owner, "a", CLEAN_TEXT + ATTRIBUTION)
    url = f"/api/v1/content/publications/{ru_id}/approve-pair"

    denied = await client.post(url, headers=bearer(partner["token"]))
    assert denied.status_code == 403

    res = await client.post(url, headers=bearer(owner["token"]))
    assert res.status_code == 200, res.text
    assert sorted(res.json()["approved"]) == sorted([ru_id, en_id])
    rows = [(await session.get(ContentPublication, pid)) for pid in (ru_id, en_id)]
    assert [row.status for row in rows] == ["approved", "approved"]
    assert all(row.approved_text_hash for row in rows)
    assert rows[0].approved_text_hash == approved_text_hash("Пост", CLEAN_TEXT + ATTRIBUTION, None)

    again = await client.post(url, headers=bearer(owner["token"]))
    assert again.status_code == 404  # nothing pending is left
    unknown = await client.post(
        "/api/v1/content/publications/999999/approve-pair", headers=bearer(owner["token"])
    )
    assert unknown.status_code == 404


async def test_a_refusal_leaves_both_pending(client, session) -> None:
    """The English text does not fit under the photo: nothing is approved."""
    owner = await make_user(client, "owner-d060b@example.com", role_codes=["owner"])
    long_en = "Sentence about travel. " * 60 + ATTRIBUTION
    item_id, ru_id, en_id = await _pair(client, owner, "b", long_en)
    media = await client.post(
        f"/api/v1/content/items/{item_id}/media",
        json={"file_key": "d060.jpg", "rights_status": "confirmed"},
        headers=PROTECTED,
    )
    assert media.status_code == 201, media.text

    res = await client.post(
        f"/api/v1/content/publications/{ru_id}/approve-pair",
        headers=bearer(owner["token"]),
    )
    assert res.status_code == 422, res.text
    assert "под фото не доставится" in res.json()["detail"]
    for pid in (ru_id, en_id):
        row = await session.get(ContentPublication, pid)
        await session.refresh(row)
        assert row.status == "pending" and row.approved_text_hash is None
