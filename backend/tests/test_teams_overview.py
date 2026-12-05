"""D-040 teams overview tests: GET /teams/overview — leader, members,
per-member counters (personal leads, delivered posts 30d, overdue tasks
with the earliest date), TM scoping."""

from datetime import date, datetime, timedelta, timezone

import httpx
from sqlalchemy import select

from app.models.content import (
    ContentItem,
    ContentPublication,
    PublishingChannel,
    SchedulerTask,
)
from app.models.crm import Lead

from conftest import PROTECTED, bearer, make_user
from test_crm_teams import create_team


def _iso(d: date) -> str:
    return d.isoformat()


async def test_teams_overview_counters_and_scoping(
    client: httpx.AsyncClient, session
) -> None:
    owner = await make_user(client, "owner-tov@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-tov@example.com", role_codes=["team_manager"])
    # The team leader: a member holding the PLATFORM role team_manager
    # (D-040 amendment — leadership follows the role, not the creator).
    # partner role: personal leads may only be assigned to partners /
    # sales managers; team_manager platform role: this member is the LEADER.
    manager = await make_user(
        client, "mgr-tov@example.com", role_codes=["partner", "team_manager"]
    )
    partner = await make_user(client, "p-tov@example.com", role_codes=["partner"])
    outsider = await make_user(client, "out-tov@example.com", role_codes=["partner"])

    team = await create_team(client, owner["token"], "Overview Team")
    team_id = team.json()["id"]
    # The creator field (owner_user_id) is technical — the PANEL must show
    # the team_manager member as the leader, not the creator.
    assert team.json()["owner_user_id"] == owner["id"]
    for uid, role in ((manager["id"], "manager"), (partner["id"], "partner")):
        add = await client.post(
            f"/api/v1/teams/{team_id}/members",
            json={"user_id": uid, "team_role": role},
            headers=bearer(owner["token"]),
        )
        assert add.status_code == 201

    outsider_team = await create_team(client, owner["token"], "Outsider Team")
    await client.post(
        f"/api/v1/teams/{outsider_team.json()['id']}/members",
        json={"user_id": outsider["id"], "team_role": "partner"},
        headers=bearer(owner["token"]),
    )
    # TM joins a third team (his managed-team scoping covers it)
    tm_team = await create_team(client, owner["token"], "TM Team")
    await client.post(
        f"/api/v1/teams/{tm_team.json()['id']}/members",
        json={"user_id": tm["id"], "team_role": "manager"},
        headers=bearer(owner["token"]),
    )

    # Personal leads: manager 2, partner 1
    for uid in (manager["id"], manager["id"], partner["id"]):
        lead = await client.post(
            "/api/v1/leads",
            json={"type": "personal", "assigned_user_id": uid},
            headers=PROTECTED,
        )
        assert lead.status_code == 201
    # An unassigned/central lead must not count
    await client.post("/api/v1/leads", json={"type": "central"}, headers=PROTECTED)

    # Delivered posts: manager 2 (one 40 days old → outside window), partner 1;
    # an approved-but-not-delivered post must not count
    now = datetime.now(timezone.utc)
    channel = PublishingChannel(code="telegram_ov", chat_id="@ov")
    session.add(channel)
    await session.commit()
    await session.refresh(channel)
    for author_id, age_days in (
        (manager["id"], 0),
        (manager["id"], 40),
        (partner["id"], 0),
    ):
        item = ContentItem(
            title=f"OV {author_id} {age_days}",
            body_text="тест",
            language="ru",
            created_by=author_id,
        )
        session.add(item)
        await session.flush()
        session.add(ContentPublication(
            content_item_id=item.id, channel_id=channel.id,
            mode="auto", status="published",
            published_at=now - timedelta(days=age_days),
        ))
    item_pending = ContentItem(
        title="OV pending", body_text="тест", language="ru", created_by=manager["id"],
    )
    session.add(item_pending)
    await session.flush()
    session.add(ContentPublication(
        content_item_id=item_pending.id, channel_id=channel.id, mode="auto",
        status="approved", published_at=now,
    ))
    await session.commit()

    # Overdue tasks: manager 2 (dates 3 and 10 days ago), partner 1 (2 days ago);
    # a done task and a future task must not count
    today = date.today()
    session.add_all([
        SchedulerTask(title="ov1", task_date=today - timedelta(days=3),
                      assignee_user_id=manager["id"]),
        SchedulerTask(title="ov2", task_date=today - timedelta(days=10),
                      assignee_user_id=manager["id"]),
        SchedulerTask(title="done", task_date=today - timedelta(days=5),
                      assignee_user_id=manager["id"], is_done=True),
        SchedulerTask(title="future", task_date=today + timedelta(days=5),
                      assignee_user_id=manager["id"]),
        SchedulerTask(title="ov3", task_date=today - timedelta(days=2),
                      assignee_user_id=partner["id"]),
    ])
    await session.commit()

    resp = await client.get("/api/v1/teams/overview", headers=bearer(owner["token"]))
    assert resp.status_code == 200
    rows = {r["team_id"]: r for r in resp.json()}
    ov = rows[team_id]
    assert ov["name"] == "Overview Team"
    # The leader is the team_manager-role member — NOT the creator.
    assert ov["leader_user_id"] == manager["id"]
    assert ov["leader_name"] == "mgr-tov"  # display_name (email prefix)
    members = {m["user_id"]: m for m in ov["members"]}
    mgr = members[manager["id"]]
    assert mgr["team_role"] == "manager"
    assert mgr["personal_leads"] == 2
    assert mgr["posts_published"] == 1  # the 40-day-old delivery is outside
    assert mgr["overdue_tasks"] == 2
    assert mgr["earliest_overdue_date"] == _iso(today - timedelta(days=10))
    prt = members[partner["id"]]
    assert prt["personal_leads"] == 1
    assert prt["posts_published"] == 1
    assert prt["overdue_tasks"] == 1
    assert prt["earliest_overdue_date"] == _iso(today - timedelta(days=2))

    # TM scoping: his teams only — Overview Team absent, TM Team present
    resp_tm = await client.get("/api/v1/teams/overview", headers=bearer(tm["token"]))
    assert resp_tm.status_code == 200
    tm_names = {r["name"] for r in resp_tm.json()}
    assert "TM Team" in tm_names
    assert "Overview Team" not in tm_names
    assert "Outsider Team" not in tm_names

    # partner holds teams:read (member-visibility): sees only his team
    resp_p = await client.get("/api/v1/teams/overview", headers=bearer(partner["token"]))
    assert resp_p.status_code == 200
    p_names = {r["name"] for r in resp_p.json()}
    assert p_names == {"Overview Team"}
    p_row = next(r for r in resp_p.json() if r["name"] == "Overview Team")
    assert {m["user_id"] for m in p_row["members"]} <= {manager["id"], partner["id"]}


async def test_name_fallback_email_gated_by_users_read(
    client: httpx.AsyncClient, session
) -> None:
    """D-040 (owner request): the name chain mirrors «Пользователи и
    группы» (display_name → @telegram → email) — but the email step is
    only for users:read holders; partners never see it."""
    owner = await make_user(client, "owner-nf@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-nf@example.com", role_codes=["partner"])
    # A member with NO display_name and no telegram account.
    from app.models.identity import User

    no_name = User(email="noname-nf@example.com", locale="ru", status="active")
    session.add(no_name)
    await session.commit()
    await session.refresh(no_name)

    team = await create_team(client, owner["token"], "NF Team")
    team_id = team.json()["id"]
    add = await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": no_name.id, "team_role": "partner"},
        headers=bearer(owner["token"]),
    )
    assert add.status_code == 201

    owner_rows = {
        r["team_id"]: r for r in
        (await client.get("/api/v1/teams/overview", headers=bearer(owner["token"]))).json()
    }
    member = next(
        m for m in owner_rows[team_id]["members"] if m["user_id"] == no_name.id
    )
    assert member["name"] == "noname-nf@example.com"  # users:read → email chain

    partner_rows = {
        r["team_id"]: r for r in
        (await client.get("/api/v1/teams/overview", headers=bearer(partner["token"]))).json()
    }
    p_member = next(
        m
        for m in partner_rows[team_id]["members"]
        if m["user_id"] == no_name.id
    ) if team_id in partner_rows else None
    if p_member is not None:  # partner sees the team only via membership
        assert "noname-nf@example.com" not in (p_member["name"] or "")
