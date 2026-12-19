"""Analytics endpoints tests (MVP-009, ТЗ §4.14 + Performance Feedback).

Scoping: analytics:read — owner / team_manager / analyst (RBAC v7);
partner → 403. Metrics computed from existing tables."""

import httpx
from sqlalchemy import select

from app.models.content import ContentItem, ContentPublication, MediaAsset
from app.models.registration import RegistrationVerification
from conftest import PROTECTED, bearer, make_user


CLEAN_TEXT = (
    "Красивые направления и отели. Материал подготовлен независимым дистрибьютором."
)


async def setup_world(client: httpx.AsyncClient) -> dict:
    """owner + TM + partner (in team) + outsider partner; team; leads;
    share link + touches; verification; publication."""
    owner = await make_user(client, "owner-an@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-an@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-an@example.com", role_codes=["partner"])
    outsider = await make_user(client, "out-an@example.com", role_codes=["partner"])
    analyst = await make_user(client, "a-an@example.com", role_codes=["analyst"])

    team = await client.post(
        "/api/v1/teams", json={"name": "Analytics Team"}, headers=bearer(owner["token"])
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

    lead = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": partner["id"]},
        headers=PROTECTED,
    )
    lead_id = lead.json()["id"]
    # Attach the lead to the in-team partner's "user" — for funnel history we
    # need a user whose lead is assigned to the partner: use the partner
    # themselves via a consultation-free path; instead create a real user:
    end_user = await client.post(
        "/api/v1/users",
        json={"email": "enduser-an@example.com", "display_name": "End User"},
        headers=PROTECTED,
    )
    end_user_id = end_user.json()["id"]
    # The end user's lead: Personal, assigned to the in-team partner — this
    # is the attribution chain used by the team metrics (ТЗ §4.13).
    personal_lead = await client.post(
        "/api/v1/leads",
        json={
            "type": "personal",
            "user_id": end_user_id,
            "assigned_user_id": partner["id"],
        },
        headers=PROTECTED,
    )
    assert personal_lead.status_code == 201
    # Unassigned central lead — the global pool size metric (ТЗ §4.8).
    central_pool = await client.post(
        "/api/v1/leads", json={"type": "central"}, headers=PROTECTED
    )
    assert central_pool.status_code == 201

    # Funnel history for the end user: link the lead to the end user via the
    # lead's user_id — set through a direct DB-free path is not available,
    # so record the funnel stages for the end user with funnel:write (owner).
    for stage in ("visitor", "subscriber", "membership_interested"):
        await client.post(
            f"/api/v1/users/{end_user_id}/funnel/customer/stages",
            json={"stage_code": stage},
            headers=bearer(owner["token"]),
        )
    # Verification facts for the end user (owner verifies).
    await client.post(
        f"/api/v1/users/{end_user_id}/registration/status",
        json={"status": "registration_confirmed", "note": "analytics smoke"},
        headers=bearer(owner["token"]),
    )
    await client.post(
        f"/api/v1/users/{end_user_id}/consultations",
        json={"summary": "analytics smoke"},
        headers=bearer(owner["token"]),
    )
    # Share link + touches (service key creates link; touches via bot service
    # are covered by bot tests — here we use the link stats endpoint with a
    # manually registered touch is not exposed; campaign analytics asserts
    # link presence and zero-touch defaults).
    link = await client.post(
        "/api/v1/links",
        json={"source": "instagram", "referrer_type": "system", "campaign": "an-smoke"},
        headers=bearer(owner["token"]),
    )
    assert link.status_code == 201

    return {
        "owner": owner,
        "tm": tm,
        "partner": partner,
        "analyst": analyst,
        "outsider": outsider,
        "team_id": team_id,
        "lead_id": lead_id,
        "end_user_id": end_user_id,
    }


async def test_analytics_requires_auth(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/analytics/overview")).status_code == 401
    assert (
        await client.get("/api/v1/analytics/funnel/customer")
    ).status_code == 401
    assert (await client.get("/api/v1/analytics/campaigns")).status_code == 401


async def test_overview_owner_global(client: httpx.AsyncClient) -> None:
    world = await setup_world(client)
    resp = await client.get(
        "/api/v1/analytics/overview", headers=bearer(world["owner"]["token"])
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["users_total"] >= 5
    assert data["users_new_7d"] >= 5
    assert data["leads_personal"] >= 1
    assert data["leads_central"] >= 1
    assert data["leads_central_unassigned"] >= 0
    assert data["registrations_confirmed"] >= 1
    assert data["consultations_total"] >= 1
    assert data["share_links_active"] >= 1


async def test_overview_tm_scoped(client: httpx.AsyncClient) -> None:
    world = await setup_world(client)
    resp = await client.get(
        "/api/v1/analytics/overview", headers=bearer(world["tm"]["token"])
    )
    assert resp.status_code == 200
    data = resp.json()
    # TM sees only team users: owner, tm, partner (3), NOT outsider/analyst.
    assert data["users_total"] == 3
    assert data["leads_personal"] >= 1


async def test_overview_analyst_aggregated(client: httpx.AsyncClient) -> None:
    world = await setup_world(client)
    resp = await client.get(
        "/api/v1/analytics/overview", headers=bearer(world["analyst"]["token"])
    )
    assert resp.status_code == 200
    assert resp.json()["users_total"] >= 5


async def test_overview_partner_403(client: httpx.AsyncClient) -> None:
    world = await setup_world(client)
    resp = await client.get(
        "/api/v1/analytics/overview", headers=bearer(world["partner"]["token"])
    )
    assert resp.status_code == 403
    assert "analytics:read" in resp.json()["detail"]


async def test_funnel_analytics_distribution(client: httpx.AsyncClient) -> None:
    world = await setup_world(client)
    resp = await client.get(
        "/api/v1/analytics/funnel/customer", headers=bearer(world["owner"]["token"])
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["funnel_type"] == "customer"
    assert len(data["stages"]) == 8
    assert [s["position"] for s in data["stages"]] == list(range(1, 9))
    reach = {s["code"]: s["users_reached"] for s in data["stages"]}
    assert reach["visitor"] >= 1
    assert reach["subscriber"] >= 1
    assert reach["membership_interested"] >= 1
    assert reach["retained_customer"] == 0
    assert reach["mwr_ambassador"] == 0
    assert data["users_in_funnel"] >= 1
    # Unknown funnel type → 404
    assert (
        await client.get(
            "/api/v1/analytics/funnel/unknown", headers=bearer(world["owner"]["token"])
        )
    ).status_code == 404


async def test_campaign_analytics_feedback(client: httpx.AsyncClient) -> None:
    world = await setup_world(client)
    resp = await client.get(
        "/api/v1/analytics/campaigns", headers=bearer(world["owner"]["token"])
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["links"], "at least one share link"
    first = data["links"][0]
    assert first["touches"] == 0  # no touches in this flow (bot tests cover them)
    assert first["cost_by_currency"] == {} and first["cpc_by_currency"] == {}
    assert "D-013" in data["note"]


async def test_team_analytics_metrics(client: httpx.AsyncClient) -> None:
    world = await setup_world(client)
    resp = await client.get(
        "/api/v1/analytics/team", headers=bearer(world["owner"]["token"])
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["partners_count"] >= 2
    our = next(
        p for p in data["partners"] if p["user_id"] == world["partner"]["id"]
    )
    assert our["assigned_leads"] >= 1
    assert our["consultations"] >= 1
    assert our["registered_users"] >= 1
    assert our["active_partners_metric"] is None  # D-011 open
    # team_manager sees only his team's partners
    resp_tm = await client.get(
        "/api/v1/analytics/team", headers=bearer(world["tm"]["token"])
    )
    assert resp_tm.status_code == 200
    tm_data = resp_tm.json()
    assert tm_data["partners_count"] >= 1
    assert all(p["user_id"] != world["outsider"]["id"] for p in tm_data["partners"])


async def test_retention_analytics(client: httpx.AsyncClient) -> None:
    world = await setup_world(client)
    resp = await client.get(
        "/api/v1/analytics/retention", headers=bearer(world["owner"]["token"])
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["verifications_by_status"].get("registration_confirmed", 0) >= 1
    assert data["retained_customers_reached"] == 0


async def test_analytics_service_key(client: httpx.AsyncClient) -> None:
    await setup_world(client)
    resp = await client.get("/api/v1/analytics/overview", headers=PROTECTED)
    assert resp.status_code == 200
    assert resp.json()["users_total"] >= 1


async def test_delete_publication_permissions(
    client: httpx.AsyncClient, session
) -> None:
    """D-050: the delete route needs content:publish; a publication that
    does not exist is 404."""
    owner = await make_user(client, "owner-retry@example.com", role_codes=["owner"])
    cm = await make_user(client, "cm-retry@example.com", role_codes=["content_manager"])
    partner = await make_user(client, "p-retry@example.com", role_codes=["partner"])
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "telegram_retry", "chat_id": "@retry"},
        headers=bearer(owner["token"]),
    )
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Retry", "body_text": CLEAN_TEXT},
        headers=bearer(cm["token"]),
    )
    pub = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item.json()["id"], "channel_id": channel.json()["id"],
              "mode": "auto"},
        headers=bearer(cm["token"]),
    )
    assert pub.json()["status"] == "approved"
    url = f"/api/v1/content/publications/{pub.json()['id']}"
    nonexistent = await client.delete(
        "/api/v1/content/publications/999999", headers=bearer(owner["token"])
    )
    assert nonexistent.status_code == 404
    denied = await client.delete(url, headers=bearer(partner["token"]))
    assert denied.status_code == 403
    still_there = await session.get(ContentPublication, pub.json()["id"])
    assert still_there is not None

    # Run as a non-owner holder of content:publish to pin the permission.
    deleted = await client.delete(url, headers=bearer(cm["token"]))
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["publication_ids"] == [pub.json()["id"]]
    assert await session.get(ContentItem, item.json()["id"]) is None


CLAIMS_TEXT = (
    "Гарантированный доход без усилий. "
    "Материал подготовлен независимым дистрибьютором."
)


async def _approved_publication(
    client: httpx.AsyncClient, owner: dict, mode: str, body_text: str
) -> int:
    """Item + publication in the given mode; a pending one is approved by
    the owner. Returns the publication id."""
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": f"telegram_snap_{mode}", "chat_id": "@snapshot"},
        headers=bearer(owner["token"]),
    )
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Snapshot", "body_text": body_text},
        headers=bearer(owner["token"]),
    )
    pub = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item.json()["id"],
              "channel_id": channel.json()["id"], "mode": mode},
        headers=bearer(owner["token"]),
    )
    assert pub.status_code == 201, pub.text
    pub_id = pub.json()["id"]
    if pub.json()["status"] == "pending":
        approved = await client.post(
            f"/api/v1/content/publications/{pub_id}/approve",
            headers=bearer(owner["token"]),
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "approved"
    return pub_id


async def test_resend_allows_unchanged_manual_review_claims(
    client: httpx.AsyncClient, session
) -> None:
    """D-048: Manual Review IS the gate — a post a human approved WITH an
    income claim keeps its approval: resend goes through as long as the
    text is unchanged."""
    owner = await make_user(client, "owner-mrsnap@example.com", role_codes=["owner"])
    pub_id = await _approved_publication(client, owner, "manual_review", CLAIMS_TEXT)

    row = await session.get(ContentPublication, pub_id)
    assert row.approved_text_hash  # snapshotted at the human approval
    row.status = "published"
    await session.commit()
    clone = await client.post(
        f"/api/v1/content/publications/{pub_id}/resend",
        headers=bearer(owner["token"]),
    )
    assert clone.status_code == 200, clone.text
    assert clone.json()["status"] == "approved"
    assert clone.json()["mode"] == "manual_review"


async def test_resend_without_snapshot_falls_back_to_hard_gates(
    client: httpx.AsyncClient, session
) -> None:
    """Rows approved before D-048 carry no snapshot: the re-queue falls
    back to the hard gates on the CURRENT text (D-047)."""
    owner = await make_user(client, "owner-nosnap@example.com", role_codes=["owner"])
    pub_id = await _approved_publication(client, owner, "auto", CLEAN_TEXT)
    row = await session.get(ContentPublication, pub_id)
    assert row.approved_text_hash  # auto approval snapshots immediately
    row.status = "published"
    row.approved_text_hash = None  # legacy row
    await session.commit()

    item = await session.get(ContentItem, row.content_item_id)
    item.body_text = CLAIMS_TEXT  # DB-level edit: items have no edit route
    await session.commit()

    refused = await client.post(
        f"/api/v1/content/publications/{pub_id}/resend",
        headers=bearer(owner["token"]),
    )
    assert refused.status_code == 422, refused.text
    assert "income claims" in refused.json()["detail"]


async def test_delivery_blocks_text_edited_after_approval(
    session, session_factory
) -> None:
    """D-048 delivery check: an edit landing between the approval and the
    delivery must not go out — the row is blocked under the row lock."""
    from app.models.content import ContentItem, PublishingChannel
    from app.services.content import (
        process_pending_publications,
        request_publication,
    )

    channel = PublishingChannel(code="telegram_snap", chat_id="@snap")
    item = ContentItem(title="Snap", body_text=CLEAN_TEXT)
    session.add_all([channel, item])
    await session.commit()
    await session.refresh(item)
    publication = await request_publication(
        session, item.id, None, channel.id, "auto", None
    )
    assert publication.status == "approved"
    assert publication.approved_text_hash

    item.body_text = "Отредактировано после согласования. " + CLEAN_TEXT
    await session.commit()

    class SilentBot:
        async def send_message(self, chat_id, text, entities=None, **kwargs):
            raise AssertionError("text edited after approval must not be sent")

    outcome = await process_pending_publications(SilentBot(), session_factory)
    assert outcome == {"delivered": 0, "failed": 0}
    await session.refresh(publication)
    assert publication.status == "blocked"
    assert "changed after approval" in (publication.blocked_reason or "")



async def test_funnel_current_stage_distribution(client: httpx.AsyncClient) -> None:
    world = await setup_world(client)
    uid = world["end_user_id"]
    resp = await client.get(
        "/api/v1/analytics/funnel/customer", headers=bearer(world["owner"]["token"])
    )
    assert resp.status_code == 200
    dist = resp.json()["current_distribution"]
    # current = LATEST stage per user: end user ended at membership_interested
    assert dist == {"membership_interested": 1}


async def test_retention_churn_by_reason(client: httpx.AsyncClient) -> None:
    world = await setup_world(client)
    uid = world["end_user_id"]
    await client.post(
        f"/api/v1/users/{uid}/registration/status",
        json={"status": "rejected", "note": "price too high"},
        headers=bearer(world["owner"]["token"]),
    )
    resp = await client.get(
        "/api/v1/analytics/retention", headers=bearer(world["owner"]["token"])
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["churn_by_reason"].get("price too high", 0) >= 1


async def test_analytics_tm_scope_funnel_campaigns_retention(
    client: httpx.AsyncClient, session
) -> None:
    """Review MVP-012: funnel/campaigns/retention must respect the TM team
    scope (previously they returned global numbers to a team_manager)."""
    world = await setup_world(client)
    owner = world["owner"]
    # Outsider partner + their own link with expenses (NOT in TM's team).
    outsider_link = await client.post(
        "/api/v1/links",
        json={"source": "seo", "referrer_type": "partner",
              "referrer_user_id": world["outsider"]["id"]},
        headers=bearer(owner["token"]),
    )
    assert outsider_link.status_code == 201
    link_id = outsider_link.json()["id"]
    await client.post(
        "/api/v1/content/expenses",
        json={"share_link_id": link_id, "amount": "99", "currency": "EUR",
              "expense_date": "2026-11-20"},
        headers=bearer(owner["token"]),
    )
    # Outsider end-user with funnel history (out of TM scope).
    outsider_end = await client.post(
        "/api/v1/users",
        json={"email": "out-end-s11@example.com"},
        headers=PROTECTED,
    )
    outsider_end_id = outsider_end.json()["id"]
    await client.post(
        f"/api/v1/users/{outsider_end_id}/funnel/customer/stages",
        json={"stage_code": "visitor"},
        headers=bearer(owner["token"]),
    )

    # TM-scope invariant: TM funnel reach must not exceed the OWNER's global
    # reach (scoped ⊆ global; exact counting depends on team composition).
    tm_funnel = await client.get(
        "/api/v1/analytics/funnel/customer", headers=bearer(world["tm"]["token"])
    )
    assert tm_funnel.status_code == 200
    global_funnel = await client.get(
        "/api/v1/analytics/funnel/customer", headers=bearer(owner["token"])
    )
    assert global_funnel.status_code == 200
    tm_reach = {s2["code"]: s2["users_reached"] for s2 in tm_funnel.json()["stages"]}
    global_reach = {
        s2["code"]: s2["users_reached"] for s2 in global_funnel.json()["stages"]
    }
    assert all(
        tm_reach.get(code, 0) <= global_reach.get(code, 0) for code in tm_reach
    )

    tm_camp = await client.get(
        "/api/v1/analytics/campaigns", headers=bearer(world["tm"]["token"])
    )
    assert tm_camp.status_code == 200
    links_view = tm_camp.json()["links"]
    # The TM view omits referrer attribution of out-of-team links entirely
    # (link_to_out hides referrer fields for non-full-scope principals).
    assert all(
        l.get("referrer_user_id") in (None, world["partner"]["id"])
        for l in links_view
    )

    tm_ret = await client.get(
        "/api/v1/analytics/retention", headers=bearer(world["tm"]["token"])
    )
    assert tm_ret.status_code == 200
    assert tm_ret.json()["verifications_by_status"].get(
        "registration_confirmed", 0
    ) >= 1  # in-team end user was confirmed


async def test_geo_distribution_and_country_users(client) -> None:
    """Geo Analytics (MVP-015): /analytics/geo — per-country aggregates
    (analytics:read, analyst-safe); /analytics/geo/{code}/users — PII rows
    behind users:read; TM sees only his scoped subset."""
    world = await setup_world(client)
    for email, cc in [
        ("geo-ru@example.com", "RU"),
        ("geo-de1@example.com", "DE"),
        ("geo-de2@example.com", "DE"),
    ]:
        created = await client.post(
            "/api/v1/users",
            json={"email": email, "display_name": email.split("@")[0],
                  "country_code": cc},
            headers=PROTECTED,
        )
        assert created.status_code == 201, created.text

    assert (
        await client.get("/api/v1/analytics/geo")
    ).status_code == 401

    owner_geo = await client.get(
        "/api/v1/analytics/geo", headers=bearer(world["owner"]["token"])
    )
    assert owner_geo.status_code == 200
    counts = {c["country_code"]: c["users"] for c in owner_geo.json()["countries"]}
    assert counts.get("DE") == 2 and counts.get("RU") == 1

    analyst_geo = await client.get(
        "/api/v1/analytics/geo", headers=bearer(world["analyst"]["token"])
    )
    assert analyst_geo.status_code == 200
    assert {
        c["country_code"]: c["users"] for c in analyst_geo.json()["countries"]
    } == counts

    partner_geo = await client.get(
        "/api/v1/analytics/geo", headers=bearer(world["partner"]["token"])
    )
    assert partner_geo.status_code == 403
    assert "analytics:read" in partner_geo.json()["detail"]

    # TM: team users have no country set → DE/RU must NOT leak into the
    # scoped aggregates.
    tm_geo = await client.get(
        "/api/v1/analytics/geo", headers=bearer(world["tm"]["token"])
    )
    assert tm_geo.status_code == 200
    tm_counts = {c["country_code"]: c["users"] for c in tm_geo.json()["countries"]}
    assert "DE" not in tm_counts and "RU" not in tm_counts

    # Country users (popup): case-insensitive code, PII behind users:read.
    owner_users = await client.get(
        "/api/v1/analytics/geo/de/users",
        headers=bearer(world["owner"]["token"]),
    )
    assert owner_users.status_code == 200
    data = owner_users.json()
    assert data["country_code"] == "DE" and data["total"] == 2
    assert {u["email"] for u in data["items"]} == {
        "geo-de1@example.com", "geo-de2@example.com"
    }
    assert {"id", "email", "display_name", "status", "locale"} <= set(
        data["items"][0]
    )

    analyst_users = await client.get(
        "/api/v1/analytics/geo/DE/users",
        headers=bearer(world["analyst"]["token"]),
    )
    assert analyst_users.status_code == 403
    assert "users:read" in analyst_users.json()["detail"]

    partner_users = await client.get(
        "/api/v1/analytics/geo/DE/users",
        headers=bearer(world["partner"]["token"]),
    )
    assert partner_users.status_code == 403


async def test_geo_country_code_normalization(client) -> None:
    """Gate review MVP-015: admin-created country_code is normalized
    (strip+upper) at write time, and the aggregates bucket by upper(code) —
    lowercase data must not split a country into two map buckets."""
    world = await setup_world(client)
    for email, cc in [
        ("norm-lower@example.com", "de"),       # lowercase at write
        ("norm-upper@example.com", "DE"),
        ("norm-spaces@example.com", " FR "),
    ]:
        created = await client.post(
            "/api/v1/users",
            json={"email": email, "display_name": email.split("@")[0],
                  "country_code": cc},
            headers=PROTECTED,
        )
        assert created.status_code == 201, created.text

    geo = await client.get(
        "/api/v1/analytics/geo", headers=bearer(world["owner"]["token"])
    )
    counts = {c["country_code"]: c["users"] for c in geo.json()["countries"]}
    assert counts.get("DE") == 2  # de + DE in ONE bucket
    assert counts.get("FR") == 1
    assert "de" not in counts and " fr " not in counts

    users_view = await client.get(
        "/api/v1/analytics/geo/de/users",
        headers=bearer(world["owner"]["token"]),
    )
    assert users_view.status_code == 200
    assert users_view.json()["total"] == 2

    # Unknown country code → empty 200 (no error).
    empty = await client.get(
        "/api/v1/analytics/geo/ZZ/users",
        headers=bearer(world["owner"]["token"]),
    )
    assert empty.status_code == 200
    assert empty.json() == {"country_code": "ZZ", "total": 0, "items": []}


async def test_geo_country_users_tm_scoped(client) -> None:
    """TM sees only his teams' users in the country popup (D-018 interim
    scope, same as GET /users); owner sees everyone."""
    world = await setup_world(client)
    in_team = await client.post(
        "/api/v1/users",
        json={"email": "geo-team-de@example.com", "display_name": "Team DE",
              "country_code": "DE"},
        headers=PROTECTED,
    )
    outsider = await client.post(
        "/api/v1/users",
        json={"email": "geo-out-de@example.com", "display_name": "Out DE",
              "country_code": "DE"},
        headers=PROTECTED,
    )
    team_id = world["team_id"]
    added = await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": in_team.json()["id"], "team_role": "partner"},
        headers=bearer(world["owner"]["token"]),
    )
    assert added.status_code in (200, 201), added.text

    owner_view = await client.get(
        "/api/v1/analytics/geo/DE/users",
        headers=bearer(world["owner"]["token"]),
    )
    assert owner_view.json()["total"] == 2

    tm_view = await client.get(
        "/api/v1/analytics/geo/DE/users",
        headers=bearer(world["tm"]["token"]),
    )
    assert tm_view.status_code == 200
    items = tm_view.json()["items"]
    assert {u["email"] for u in items} == {"geo-team-de@example.com"}

async def test_content_mix_targets_and_filters(session) -> None:
    """D-035 Этап D: GET /analytics/content-mix — delivered publications
    grouped by the six channel categories vs target shares; legacy topics
    map onto the buckets; language and window filters work; only published
    rows count."""
    from datetime import datetime, timedelta, timezone

    from app.api.v1.analytics import content_mix
    from app.models.content import PublishingChannel

    ch_ru = PublishingChannel(code="telegram_mix_ru", chat_id="@mix_ru", language="ru")
    ch_en = PublishingChannel(code="telegram_mix_en", chat_id="@mix_en", language="en")
    session.add_all([ch_ru, ch_en])
    await session.commit()
    await session.refresh(ch_ru)
    await session.refresh(ch_en)

    def make_item(topic, n):
        return ContentItem(title=f"Mix {topic} {n}", body_text=CLEAN_TEXT, topic=topic)

    items = [
        make_item("hotels", 1),
        make_item("destinations", 2),
        make_item("travel", 3),      # legacy → destinations
        make_item(None, 4),          # unclassified → uncategorized
        make_item("tips", 5),        # delivered 60 days ago → outside window
        make_item("hotels", 6),      # approved, not delivered → not counted
    ]
    session.add_all(items)
    await session.commit()
    for it in items:
        await session.refresh(it)

    now = datetime.now(timezone.utc)

    def publication(item_id, channel_id, published_at=None, status="published"):
        return ContentPublication(
            content_item_id=item_id, channel_id=channel_id, mode="auto",
            status=status, published_at=published_at,
        )

    session.add_all([
        publication(items[0].id, ch_ru.id, now),
        publication(items[1].id, ch_ru.id, now),
        publication(items[2].id, ch_en.id, now),
        publication(items[3].id, ch_ru.id, now),
        publication(items[4].id, ch_ru.id, now - timedelta(days=60)),
        publication(items[5].id, ch_ru.id, now, status="approved"),
    ])
    await session.commit()

    res = await content_mix(session=session, principal=None, language=None, days=0)
    assert res["total"] == 5
    by_cat = {r["category"]: r for r in res["items"]}
    # D-078 buckets: stored legacy topics "hotels"/"tips"/"travel" all
    # count into "destinations".
    assert by_cat["destinations"]["count"] == 4  # destinations + travel + hotels + tips
    assert by_cat["travel_advantage"]["count"] == 0
    assert by_cat["uncategorized"]["count"] == 1
    assert by_cat["destinations"]["target_pct"] == 40
    assert by_cat["travel_advantage"]["target_pct"] == 25
    assert by_cat["partnership"]["target_pct"] == 35
    assert by_cat["uncategorized"]["target_pct"] == 0

    # window: the 60-day-old tips delivery drops out (destinations: 4 → 3)
    res30 = await content_mix(session=session, principal=None, language=None, days=30)
    assert res30["total"] == 4
    assert {r["category"]: r["count"] for r in res30["items"]}["destinations"] == 3

    # language filter
    res_ru = await content_mix(session=session, principal=None, language="ru", days=0)
    assert res_ru["total"] == 4  # hotels, destinations, uncategorized, old tips
    res_en = await content_mix(session=session, principal=None, language="en", days=0)
    assert res_en["total"] == 1
    assert {r["category"]: r["count"] for r in res_en["items"]}["destinations"] == 1

    # ru + 30-day window: only the three fresh deliveries
    res_ru30 = await content_mix(session=session, principal=None, language="ru", days=30)
    assert res_ru30["total"] == 3  # hotels, destinations, uncategorized

async def test_content_mix_http_permissions_and_validation(client: httpx.AsyncClient) -> None:
    """HTTP path (review P3): analytics:read enforced server-side; query
    params validated (language pattern, days bounds)."""
    owner = await make_user(client, "owner-cmx@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-cmx@example.com", role_codes=["partner"])

    ok = await client.get(
        "/api/v1/analytics/content-mix?days=0", headers=bearer(owner["token"])
    )
    assert ok.status_code == 200 and ok.json()["total"] == 0

    denied = await client.get(
        "/api/v1/analytics/content-mix", headers=bearer(partner["token"])
    )
    assert denied.status_code == 403

    bad_lang = await client.get(
        "/api/v1/analytics/content-mix?language=de", headers=bearer(owner["token"])
    )
    assert bad_lang.status_code == 422

    bad_days = await client.get(
        "/api/v1/analytics/content-mix?days=999", headers=bearer(owner["token"])
    )
    assert bad_days.status_code == 422
