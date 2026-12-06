"""D-041 leads readability tests: GET /leads rows carry resolved names
(display_name → @tg → email, the email step only for users:read holders)
and the assignee's team names; bare ORM fields unchanged."""

import httpx
from sqlalchemy import text

from app.models.identity import UserRole

from conftest import PROTECTED, bearer, make_user
from test_crm_teams import create_team


async def test_leads_names_and_email_gating(
    client: httpx.AsyncClient, session
) -> None:
    owner = await make_user(client, "owner-lr@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-lr@example.com", role_codes=["partner"])
    # Assignee without display_name: email fallback only for users:read.
    from app.models.identity import User

    no_name = User(email="noname-lr@example.com", locale="ru", status="active")
    session.add(no_name)
    await session.flush()
    # personal leads may be assigned only to partners/sales managers
    role_id = (
        await session.execute(text("SELECT id FROM roles WHERE code = 'partner'"))
    ).scalar_one()
    session.add(UserRole(user_id=no_name.id, role_id=role_id))
    await session.commit()
    await session.refresh(no_name)

    lead = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": no_name.id},
        headers=PROTECTED,
    )
    assert lead.status_code == 201, lead.text

    owner_view = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    assert owner_view.status_code == 200
    row = next(
        r for r in owner_view.json() if r["id"] == lead.json()["id"]
    )
    # owner holds users:read → the full Users-page name chain
    assert row["assigned_user_name"] == "noname-lr@example.com"
    assert row["assigned_user_teams"] == []

    partner_view = await client.get("/api/v1/leads", headers=bearer(partner["token"]))
    assert partner_view.status_code in (200, 403)
    if partner_view.status_code == 200:
        prow = next(
            (r for r in partner_view.json() if r["id"] == lead.json()["id"]),
            None,
        )
        if prow is not None:  # scoping may hide it; when visible — no email
            assert prow["assigned_user_name"] != "noname-lr@example.com"

    # The compliance-critical negative case (review P2): a viewer WITHOUT
    # users:read (e.g. the display-name-less partner themselves, whose
    # scope = leads assigned to them) must see «Участник #id», never the
    # email — pinned at the helper level (the same code the endpoint uses).
    from app.services.names import resolve_user_names

    names = await resolve_user_names(session, [no_name.id], can_see_email=False)
    assert names[no_name.id] == f"Участник #{no_name.id}"
    names_email = await resolve_user_names(session, [no_name.id], can_see_email=True)
    assert names_email[no_name.id] == "noname-lr@example.com"


async def test_leads_names_and_team_badge(client: httpx.AsyncClient) -> None:
    """A named assignee: display name resolved; team names in
    assigned_user_teams (D-039 memberships feed the badge)."""
    owner = await make_user(client, "owner-lr2@example.com", role_codes=["owner"])
    partner = await make_user(
        client, "named-lr@example.com", role_codes=["partner"],
        display_name="Пётр Названный",
    )
    team = await create_team(client, owner["token"], "LR Team")
    add = await client.post(
        f"/api/v1/teams/{team.json()['id']}/members",
        json={"user_id": partner["id"], "team_role": "partner"},
        headers=bearer(owner["token"]),
    )
    assert add.status_code == 201

    lead = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": partner["id"]},
        headers=PROTECTED,
    )
    assert lead.status_code == 201

    listed = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    assert listed.status_code == 200
    row = next(r for r in listed.json() if r["id"] == lead.json()["id"])
    assert row["assigned_user_name"] == "Пётр Названный"
    assert row["assigned_user_teams"] == ["LR Team"]
