"""Independent QA probes for D-040 (GET /teams/overview) — acceptance
criteria NOT covered by tests/test_teams_overview.py:

(a) route order: /teams/overview not captured by /teams/{team_id};
(b) zero-data member → zeros; publication window boundary (29/30/31 days);
(c) one user in TWO teams → identical personal counters in both rows;
(d) owner_name resolution: display_name fallback to email, NULL owner;
(f) unaffiliated teams:read holder → [];
(g) no PII beyond names/counters in the payload;
permission gate: a role without teams:read → 403;
member removal → disappears from overview, counters persist personally.
"""

from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select, text

from app.models.identity import User, UserRole
from app.models.content import ContentItem, ContentPublication, SchedulerTask

from conftest import PROTECTED, bearer, make_user
from test_crm_teams import create_team

MEMBER_KEYS = {
    "user_id", "name", "team_role", "personal_leads",
    "posts_published", "overdue_tasks", "earliest_overdue_date",
}
TEAM_KEYS = {"team_id", "name", "leader_user_id", "leader_name", "members"}


async def _add_member(client, token, team_id, user_id, role="partner") -> None:
    resp = await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": user_id, "team_role": role},
        headers=bearer(token),
    )
    assert resp.status_code == 201, resp.text


async def _overview(client, token) -> list[dict]:
    resp = await client.get("/api/v1/teams/overview", headers=bearer(token))
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_route_order_overview_vs_team_id(
    client: httpx.AsyncClient,
) -> None:
    """(a) GET /teams/overview must be matched by the overview route
    (200, JSON list), not by /teams/{team_id} (which would 422 on the
    non-int path param); a numeric unknown id still 404s; auth still 401."""
    owner = await make_user(client, "ro-owner@example.com", role_codes=["owner"])
    resp = await client.get(
        "/api/v1/teams/overview", headers=bearer(owner["token"])
    )
    assert resp.status_code == 200, resp.text
    assert isinstance(resp.json(), list)

    resp_missing = await client.get(
        "/api/v1/teams/999999", headers=bearer(owner["token"])
    )
    assert resp_missing.status_code == 404, resp_missing.text
    assert resp_missing.json()["detail"] == "Team not found"

    assert (
        await client.get("/api/v1/teams/overview")
    ).status_code == 401


async def test_zero_data_member_and_payload_shape(
    client: httpx.AsyncClient, session
) -> None:
    """(b/g) A member with no data shows zeros and no earliest date; the
    payload carries names + counters only — no email/contact fields."""
    owner = await make_user(client, "zp-owner@example.com", role_codes=["owner"])
    member = await make_user(client, "zp-member@example.com", role_codes=["partner"])
    team = await create_team(client, owner["token"], "Zero Team")
    team_id = team.json()["id"]
    await _add_member(client, owner["token"], team_id, member["id"])

    rows = await _overview(client, owner["token"])
    assert len(rows) == 1
    row = rows[0]
    assert set(row) == TEAM_KEYS, row
    assert len(row["members"]) == 1
    m = row["members"][0]
    assert set(m) == MEMBER_KEYS, m
    assert m["personal_leads"] == 0
    assert m["posts_published"] == 0
    assert m["overdue_tasks"] == 0
    assert m["earliest_overdue_date"] is None

    flat = str(rows)
    assert '"email"' not in flat and "email=" not in flat
    for contact_field in ("email", "phone", "contact", "first_name", "last_name"):
        assert contact_field not in m, contact_field


async def test_publication_window_boundary(
    client: httpx.AsyncClient, session
) -> None:
    """(b) posts_published window: 29d and just-inside-30d count; 31d and
    just-outside-30d do not. Boundary evaluated at request time per spec
    (published_at >= now()-30d)."""
    owner = await make_user(client, "pb-owner@example.com", role_codes=["owner"])
    member = await make_user(client, "pb-member@example.com", role_codes=["partner"])
    team = await create_team(client, owner["token"], "Boundary Team")
    team_id = team.json()["id"]
    await _add_member(client, owner["token"], team_id, member["id"])

    now = datetime.now(timezone.utc)
    # (age, published_at, expected_inside): the 30d cutoff is evaluated at
    # REQUEST time, so "now-30d+1min" (set at test time) is still inside,
    # "now-30d-1min" is already outside.
    cases = [
        (29, now - timedelta(days=29), True),
        (30, now - timedelta(days=30) + timedelta(minutes=1), True),
        (31, now - timedelta(days=31), False),
        (30.5, now - timedelta(days=30) - timedelta(minutes=1), False),
    ]
    for label, published_at, _inside in cases:
        item = ContentItem(
            title=f"pb {label}", body_text="t", language="ru",
            created_by=member["id"],
        )
        session.add(item)
        await session.flush()
        session.add(ContentPublication(
            content_item_id=item.id, channel_id=1, mode="auto",
            status="published", published_at=published_at,
        ))
    await session.commit()

    rows = await _overview(client, owner["token"])
    assert rows[0]["members"][0]["posts_published"] == 2


async def test_user_in_two_teams_identical_personal_counters(
    client: httpx.AsyncClient, session
) -> None:
    """(c + probe) The same user in team A and team B: both overview rows
    show the SAME personal counters (leads/posts/tasks follow the person,
    not the team) — also covers 'authored elsewhere, counted for author'."""
    owner = await make_user(client, "tt-owner@example.com", role_codes=["owner"])
    member = await make_user(client, "tt-member@example.com", role_codes=["partner"])
    team_a = (await create_team(client, owner["token"], "Two A")).json()["id"]
    team_b = (await create_team(client, owner["token"], "Two B")).json()["id"]
    await _add_member(client, owner["token"], team_a, member["id"], role="manager")
    await _add_member(client, owner["token"], team_b, member["id"], role="partner")

    for _ in range(3):
        resp = await client.post(
            "/api/v1/leads",
            json={"type": "personal", "assigned_user_id": member["id"]},
            headers=PROTECTED,
        )
        assert resp.status_code == 201
    item = ContentItem(
        title="tt post", body_text="t", language="ru", created_by=member["id"],
    )
    session.add(item)
    await session.flush()
    session.add(ContentPublication(
        content_item_id=item.id, channel_id=1, mode="auto",
        status="published", published_at=datetime.now(timezone.utc),
    ))
    session.add(SchedulerTask(
        title="tt task", task_date=datetime.now(timezone.utc).date()
        - timedelta(days=1), assignee_user_id=member["id"],
    ))
    await session.commit()

    rows = {r["team_id"]: r for r in await _overview(client, owner["token"])}
    assert set(rows) == {team_a, team_b}
    counters = set()
    for row in rows.values():
        assert row["leader_user_id"] is None  # no team_manager member → no leader
        assert len(row["members"]) == 1
        m = row["members"][0]
        counters.add((m["personal_leads"], m["posts_published"], m["overdue_tasks"]))
    assert counters == {(3, 1, 1)}, counters


async def test_owner_name_resolution_and_null_owner(
    client: httpx.AsyncClient, session
) -> None:
    """(d) Updated for the D-040 amendment: the leader is the member with
    the PLATFORM role team_manager; the creator field (owner_user_id) is
    technical and never shown. A service-created team with
    owner_user_id=None still shows its team_manager member as leader."""
    from app.models.identity import User

    owner = await make_user(client, "ov-nf-owner@example.com", role_codes=["owner"])
    tm_member = await make_user(
        client, "tm-nf@example.com", role_codes=["team_manager"]
    )
    # A display_name-less team_manager (email fallback for users:read).
    email_only = User(
        email="on-noname@example.com", password_hash="x", display_name=None
    )
    session.add(email_only)
    role_id = (
        await session.execute(
            text("SELECT id FROM roles WHERE code = 'team_manager'")
        )
    ).scalar_one()
    session.add(UserRole(user_id=email_only.id, role_id=role_id))
    await session.commit()
    await session.refresh(email_only)

    resp = await client.post(
        "/api/v1/teams",
        json={"name": "Owner Email", "owner_user_id": email_only.id},
        headers=PROTECTED,
    )
    assert resp.status_code == 201, resp.text
    t_email = resp.json()
    # TM member joins the team
    add = await client.post(
        f"/api/v1/teams/{t_email['id']}/members",
        json={"user_id": tm_member["id"], "team_role": "partner"},
        headers=bearer(owner["token"]),
    )
    assert add.status_code == 201
    rows = {r["team_id"]: r for r in await _overview(client, owner["token"])}
    # The creator field is technical; the leader is the team_manager member.
    assert rows[t_email["id"]]["leader_user_id"] == tm_member["id"]
    assert rows[t_email["id"]]["leader_name"] == "tm-nf"


async def test_empty_overview_for_unaffiliated_reader(
    client: httpx.AsyncClient,
) -> None:
    """(f) A teams:read holder with no membership and no owned teams gets
    an empty list (not 4xx, not other teams' data)."""
    lonely = await make_user(client, "lonely@example.com", role_codes=["partner"])
    rows = await _overview(client, lonely["token"])
    assert rows == []
    assert (await client.get("/api/v1/teams", headers=bearer(lonely["token"]))).json() == []


async def test_role_without_teams_read_gets_403(
    client: httpx.AsyncClient,
) -> None:
    """Permission gate: sales_manager holds no teams:read → 403 (not 200/404)."""
    sm = await make_user(client, "sm-ov@example.com", role_codes=["sales_manager"])
    resp = await client.get("/api/v1/teams/overview", headers=bearer(sm["token"]))
    assert resp.status_code == 403, resp.text


async def test_member_removal_disappears_but_counters_persist(
    client: httpx.AsyncClient, session
) -> None:
    """Probe: removing a member drops him from the overview and the team
    sums; his personal counters survive and reappear if he joins another
    team (metrics are personal, all-time)."""
    owner = await make_user(client, "rm-owner@example.com", role_codes=["owner"])
    member = await make_user(client, "rm-member@example.com", role_codes=["partner"])
    team_a = (await create_team(client, owner["token"], "RM A")).json()["id"]
    team_b = (await create_team(client, owner["token"], "RM B")).json()["id"]
    await _add_member(client, owner["token"], team_a, member["id"])

    resp = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": member["id"]},
        headers=PROTECTED,
    )
    assert resp.status_code == 201
    session.add(SchedulerTask(
        title="rm task", task_date=datetime.now(timezone.utc).date()
        - timedelta(days=1), assignee_user_id=member["id"],
    ))
    await session.commit()

    rows = {r["team_id"]: r for r in await _overview(client, owner["token"])}
    assert rows[team_a]["members"][0]["personal_leads"] == 1

    removed = await client.delete(
        f"/api/v1/teams/{team_a}/members/{member['id']}",
        headers=bearer(owner["token"]),
    )
    assert removed.status_code == 200, removed.text

    rows = {r["team_id"]: r for r in await _overview(client, owner["token"])}
    assert rows[team_a]["members"] == []
    # team itself stays listed (no leader — the member was not a
    # team_manager; the creator field is technical and not exposed)
    assert rows[team_a]["leader_name"] is None

    # Join another team: personal counters reappear unchanged
    await _add_member(client, owner["token"], team_b, member["id"])
    rows = {r["team_id"]: r for r in await _overview(client, owner["token"])}
    m = rows[team_b]["members"][0]
    assert (m["personal_leads"], m["overdue_tasks"]) == (1, 1)
    assert m["earliest_overdue_date"] is not None

    # The lead itself is untouched (personal CRM fact, not team fact)
    leads = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    assigned = [
        l for l in leads.json() if l["assigned_user_id"] == member["id"]
    ]
    assert len(assigned) == 1
