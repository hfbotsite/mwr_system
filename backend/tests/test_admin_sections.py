"""Web Admin remaining-sections tests (MVP-011): Audience segmentation,
AI journal stats/results scoping, scheduled ingestion."""

import httpx
from sqlalchemy import select

from conftest import PROTECTED, bearer, make_user

CLEAN_TEXT = (
    "Красивые направления и отели. Материал подготовлен независимым дистрибьютором."
)


async def setup(client: httpx.AsyncClient) -> dict:
    owner = await make_user(client, "owner-s11@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-s11@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-s11@example.com", role_codes=["partner"])
    analyst = await make_user(client, "a-s11@example.com", role_codes=["analyst"])

    team = await client.post(
        "/api/v1/teams", json={"name": "S11 Team"}, headers=bearer(owner["token"])
    )
    team_id = team.json()["id"]
    await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": tm["id"], "team_role": "manager"},
        headers=bearer(owner["token"]),
    )
    await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": partner["id"], "team_role": "partner"},
        headers=bearer(owner["token"]),
    )
    # Users with country/locale + intent + funnel + verification for segments.
    end_user = await client.post(
        "/api/v1/users",
        json={"email": "end-s11@example.com", "display_name": "End",
              "country_code": "AE", "locale": "ru"},
        headers=PROTECTED,
    )
    end_user_id = end_user.json()["id"]
    await client.post(
        "/api/v1/me/intents",
        json={"intent_code": "travel_user", "user_id": end_user_id},
        headers=PROTECTED,
    )
    for stage in ("visitor", "subscriber"):
        await client.post(
            f"/api/v1/users/{end_user_id}/funnel/customer/stages",
            json={"stage_code": stage},
            headers=bearer(owner["token"]),
        )
    await client.post(
        f"/api/v1/users/{end_user_id}/registration/status",
        json={"status": "registration_confirmed"},
        headers=bearer(owner["token"]),
    )
    return {"owner": owner, "tm": tm, "partner": partner, "analyst": analyst,
            "end_user_id": end_user_id}


async def test_audience_segments_owner(client: httpx.AsyncClient) -> None:
    world = await setup(client)
    resp = await client.get(
        "/api/v1/analytics/audience", headers=bearer(world["owner"]["token"])
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["users_total"] >= 4
    assert data["by_country"].get("AE", 0) >= 1
    assert data["by_locale"].get("ru", 0) >= 1
    assert data["by_intent"].get("travel_user", 0) >= 1
    assert data["by_registration_status"].get("registration_confirmed", 0) >= 1
    assert data["funnel_reach"]["customer"]["visitor"] >= 1


async def test_audience_tm_scoped(client: httpx.AsyncClient) -> None:
    world = await setup(client)
    resp = await client.get(
        "/api/v1/analytics/audience", headers=bearer(world["tm"]["token"])
    )
    assert resp.status_code == 200
    data = resp.json()
    # TM team users: owner, tm, partner — end user is NOT a team member.
    assert data["users_total"] == 3
    assert data["by_intent"] == {}  # end user's intents are out of scope


async def test_audience_analyst_aggregated(client: httpx.AsyncClient) -> None:
    world = await setup(client)
    resp = await client.get(
        "/api/v1/analytics/audience", headers=bearer(world["analyst"]["token"])
    )
    assert resp.status_code == 200
    assert resp.json()["users_total"] >= 4


async def test_audience_partner_403(client: httpx.AsyncClient) -> None:
    world = await setup(client)
    resp = await client.get(
        "/api/v1/analytics/audience", headers=bearer(world["partner"]["token"])
    )
    assert resp.status_code == 403


async def test_ai_stats_aggregated_no_input_text(client: httpx.AsyncClient) -> None:
    world = await setup(client)
    owner = world["owner"]
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Лучшие отели", "body_text": "Отели и курорты"},
        headers=bearer(owner["token"]),
    )
    classify = await client.post(
        f"/api/v1/content/items/{item.json()['id']}/classify", json={},
        headers=bearer(owner["token"]),
    )
    assert classify.status_code == 200
    resp = await client.get("/api/v1/ai/stats", headers=bearer(world["analyst"]["token"]))
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 1
    assert data["by_task_type"].get("content_classification", 0) >= 1
    # Aggregated stats must NOT carry free-text payloads (PII rule).
    assert all("input_text" not in str(k) for k in data.keys())


async def test_ai_results_owner_only(client: httpx.AsyncClient) -> None:
    world = await setup(client)
    owner = world["owner"]
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "AI detail", "body_text": "Отели и направления"},
        headers=bearer(owner["token"]),
    )
    await client.post(
        f"/api/v1/content/items/{item.json()['id']}/classify", json={},
        headers=bearer(owner["token"]),
    )
    resp = await client.get(
        "/api/v1/ai/results", params={"task_type": "content_classification"},
        headers=bearer(owner["token"]),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 1
    # input_text IS exposed on the owner-only detail view (documented).
    assert any("input_text" in row for row in data["items"])
    # analyst (analytics:read only) → 403 owner-role guard
    assert (
        await client.get("/api/v1/ai/results", headers=bearer(world["analyst"]["token"]))
    ).status_code == 403
    assert (
        await client.get("/api/v1/ai/results", headers=PROTECTED)
    ).status_code == 200  # service principal trusted
    # filter by review status
    flt = await client.get(
        "/api/v1/ai/results",
        params={"task_type": "content_classification", "review_status": "pending"},
        headers=bearer(owner["token"]),
    )
    assert flt.status_code == 200
    assert all(row["review_status"] == "pending" for row in flt.json()["items"])


async def test_scheduled_ingestion_processes_active_sources(session, session_factory, monkeypatch) -> None:
    from app.models.content import ContentItem, ContentSource
    from app.services.content import process_scheduled_ingestion

    source = ContentSource(code="rss-sched", name="Sched feed", kind="rss",
                           url="https://example.com/feed", is_active=True)
    inactive = ContentSource(code="rss-off", name="Off", kind="rss",
                             url="https://example.com/off", is_active=False)
    session.add_all([source, inactive])
    await session.commit()
    await session.refresh(source)

    async def fake_fetcher(url: str):
        assert url == "https://example.com/feed"  # inactive source not fetched
        return [{"title": "Sched A", "url": "https://example.com/sa", "body": "a"}]

    outcome = await process_scheduled_ingestion(session_factory, fake_fetcher)
    assert outcome["sources_processed"] == 1
    assert outcome["created"] == 1
    assert outcome["results"][0]["source"] == "rss-sched"
    items = (await session.execute(select(ContentItem))).scalars().all()
    assert len(items) == 1

    # Per-source error tolerance: broken fetcher for one source
    async def bad_fetcher(url: str):
        raise RuntimeError("feed down")

    outcome = await process_scheduled_ingestion(session_factory, bad_fetcher)
    assert outcome["sources_processed"] == 1
    assert "error" in outcome["results"][0]

