"""Lead endpoints tests: personal/central rules, assignment, scoping (MVP-002)."""

import httpx

from conftest import PROTECTED, bearer, make_user


async def create_team(client, token, name="Team"):
    return await client.post("/api/v1/teams", json={"name": name}, headers=bearer(token))


async def add_member(client, team_id, user_id, team_role="partner", token=None):
    headers = bearer(token) if token else PROTECTED
    return await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": user_id, "team_role": team_role},
        headers=headers,
    )


async def create_lead(client, token, payload):
    return await client.post("/api/v1/leads", json=payload, headers=bearer(token))


async def test_leads_require_auth(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/leads")).status_code == 401
    assert (await client.post("/api/v1/leads", json={"type": "central"})).status_code == 401


async def test_partner_cannot_create_lead_403(client: httpx.AsyncClient) -> None:
    """Matrix: partner has leads:read but NOT leads:create (MVP-002)."""
    partner = await make_user(client, "p-nocreate@example.com", role_codes=["partner"])
    response = await create_lead(client, partner["token"], {"type": "central"})
    assert response.status_code == 403
    assert response.json()["detail"] == "Permission required: leads:create"


async def test_personal_lead_without_assignee_422(client: httpx.AsyncClient) -> None:
    tm = await make_user(client, "tm-leads@example.com", role_codes=["team_manager"])
    response = await create_lead(client, tm["token"], {"type": "personal"})
    assert response.status_code == 422
    assert response.json()["detail"] == (
        "personal leads require assigned_user_id (TZ 4.8)"
    )


async def test_personal_lead_assignee_must_be_partner_or_sales_manager(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-leads@example.com", role_codes=["owner"])
    viewer = await make_user(client, "v-leads@example.com", role_codes=["viewer"])

    bad = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": viewer["id"]},
        headers=bearer(owner["token"]),
    )
    assert bad.status_code == 422
    assert bad.json()["detail"] == (
        "assigned_user_id must have the partner or sales_manager role"
    )

    ok = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": owner["id"]},
        headers=bearer(owner["token"]),
    )
    # owner has no partner/sales_manager role either.
    assert ok.status_code == 422


async def test_central_lead_into_pool_without_assignee(
    client: httpx.AsyncClient,
) -> None:
    tm = await make_user(client, "tm-pool@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-pool@example.com", role_codes=["partner"])
    response = await create_lead(client, tm["token"], {"type": "central"})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["type"] == "central"
    assert body["assigned_user_id"] is None
    assert body["assigned_at"] is None
    assert body["created_by"] == tm["id"]
    assert body["user_id"] is None

    # Central with a valid partner assignee is also allowed at creation.
    with_assignee = await create_lead(
        client,
        tm["token"],
        {"type": "central", "assigned_user_id": partner["id"]},
    )
    assert with_assignee.status_code == 201
    assert with_assignee.json()["assigned_user_id"] == partner["id"]


async def test_lead_unknown_user_reference_422(client: httpx.AsyncClient) -> None:
    tm = await make_user(client, "tm-ref@example.com", role_codes=["team_manager"])
    response = await create_lead(
        client, tm["token"], {"type": "central", "user_id": 999999}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "user_id does not exist"

    bad_type = await create_lead(client, tm["token"], {"type": "shared"})
    assert bad_type.status_code == 422


async def test_assign_personal_lead_422(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-assign@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-assign@example.com", role_codes=["partner"])
    lead = (
        await create_lead(
            client,
            owner["token"],
            {"type": "personal", "assigned_user_id": partner["id"]},
        )
    ).json()
    response = await client.post(
        f"/api/v1/leads/{lead['id']}/assign",
        json={"user_id": owner["id"]},
        headers=bearer(owner["token"]),
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "personal leads are not reassigned (TZ 4.8)"


async def test_assign_central_lead_role_and_existence_validation(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-va@example.com", role_codes=["owner"])
    viewer = await make_user(client, "v-va@example.com", role_codes=["viewer"])
    lead = (
        await create_lead(client, owner["token"], {"type": "central"})
    ).json()

    unknown = await client.post(
        f"/api/v1/leads/{lead['id']}/assign",
        json={"user_id": 999999},
        headers=bearer(owner["token"]),
    )
    assert unknown.status_code == 422

    bad_role = await client.post(
        f"/api/v1/leads/{lead['id']}/assign",
        json={"user_id": viewer["id"]},
        headers=bearer(owner["token"]),
    )
    assert bad_role.status_code == 422
    assert bad_role.json()["detail"] == (
        "assigned_user_id must have the partner or sales_manager role"
    )

    missing_lead = await client.post(
        "/api/v1/leads/999999/assign",
        json={"user_id": viewer["id"]},
        headers=bearer(owner["token"]),
    )
    assert missing_lead.status_code == 404


async def test_assign_central_lead_by_owner_sets_assigned_at(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-c@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-c@example.com", role_codes=["partner"])
    lead = (await create_lead(client, owner["token"], {"type": "central"})).json()

    response = await client.post(
        f"/api/v1/leads/{lead['id']}/assign",
        json={"user_id": partner["id"]},
        headers=bearer(owner["token"]),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["assigned_user_id"] == partner["id"]
    assert body["assigned_at"] is not None


async def test_team_manager_assigns_only_within_his_teams(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-tm@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-as@example.com", role_codes=["team_manager"])
    member = await make_user(client, "member-as@example.com", role_codes=["partner"])
    outsider = await make_user(client, "outsider-as@example.com", role_codes=["partner"])

    team = (await create_team(client, tm["token"], "TM Assign Team")).json()
    assert (await add_member(client, team["id"], member["id"])).status_code == 201

    central = (
        await create_lead(client, owner["token"], {"type": "central"})
    ).json()

    # Outsider is not a member of TM's team → 422.
    denied = await client.post(
        f"/api/v1/leads/{central['id']}/assign",
        json={"user_id": outsider["id"]},
        headers=bearer(tm["token"]),
    )
    assert denied.status_code == 422
    assert denied.json()["detail"] == "Assignee must be a member of your teams"

    # Member of the TM's team → OK.
    ok = await client.post(
        f"/api/v1/leads/{central['id']}/assign",
        json={"user_id": member["id"]},
        headers=bearer(tm["token"]),
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["assigned_user_id"] == member["id"]

    # Owner can still reassign to anyone (the outsider).
    reassign = await client.post(
        f"/api/v1/leads/{central['id']}/assign",
        json={"user_id": outsider["id"]},
        headers=bearer(owner["token"]),
    )
    assert reassign.status_code == 200
    assert reassign.json()["assigned_user_id"] == outsider["id"]


async def test_partner_cannot_assign_403(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-noassign@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-noassign@example.com", role_codes=["partner"])
    lead = (await create_lead(client, owner["token"], {"type": "central"})).json()
    response = await client.post(
        f"/api/v1/leads/{lead['id']}/assign",
        json={"user_id": partner["id"]},
        headers=bearer(partner["token"]),
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Permission required: leads:assign"


async def test_leads_list_scoping_by_role(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-sc@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-sc@example.com", role_codes=["team_manager"])
    partner_a = await make_user(client, "pa-sc@example.com", role_codes=["partner"])
    partner_b = await make_user(client, "pb-sc@example.com", role_codes=["partner"])
    analyst = await make_user(client, "an-sc@example.com", role_codes=["analyst"])
    target_user = await make_user(client, "target-sc@example.com")

    team = (await create_team(client, tm["token"], "Scope Team")).json()
    assert (await add_member(client, team["id"], partner_a["id"])).status_code == 201

    # lead 1: personal assigned to partner_a (member of TM's team)
    l1 = (
        await create_lead(
            client,
            owner["token"],
            {"type": "personal", "user_id": target_user["id"], "assigned_user_id": partner_a["id"]},
        )
    ).json()
    # lead 2: personal assigned to partner_b (not in TM's team)
    l2 = (
        await create_lead(
            client,
            owner["token"],
            {"type": "personal", "assigned_user_id": partner_b["id"]},
        )
    ).json()
    # lead 3: central in the pool
    l3 = (
        await create_lead(client, owner["token"], {"type": "central"})
    ).json()

    # Owner sees all three.
    owner_list = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    assert owner_list.status_code == 200
    assert sorted(l["id"] for l in owner_list.json()) == sorted(
        [l1["id"], l2["id"], l3["id"]]
    )

    # partner_a sees only leads assigned to him.
    a_list = await client.get("/api/v1/leads", headers=bearer(partner_a["token"]))
    assert a_list.status_code == 200
    assert [l["id"] for l in a_list.json()] == [l1["id"]]

    # team_manager sees team-member leads: l1 (assigned to member) — not l2/l3.
    tm_list = await client.get("/api/v1/leads", headers=bearer(tm["token"]))
    assert tm_list.status_code == 200
    assert [l["id"] for l in tm_list.json()] == [l1["id"]]

    # analyst has no leads:read → 403 (permission layer).
    an_list = await client.get("/api/v1/leads", headers=bearer(analyst["token"]))
    assert an_list.status_code == 403
    assert an_list.json()["detail"] == "Permission required: leads:read"

    # type filter.
    central_only = await client.get(
        "/api/v1/leads", params={"type": "central"}, headers=bearer(owner["token"])
    )
    assert [l["id"] for l in central_only.json()] == [l3["id"]]
    personal_only = await client.get(
        "/api/v1/leads", params={"type": "personal"}, headers=bearer(partner_a["token"])
    )
    assert [l["id"] for l in personal_only.json()] == [l1["id"]]
    bad_filter = await client.get(
        "/api/v1/leads", params={"type": "wrong"}, headers=bearer(owner["token"])
    )
    assert bad_filter.status_code == 422


async def test_team_manager_sees_leads_of_team_members_users(
    client: httpx.AsyncClient,
) -> None:
    """Scope rule: lead.user_id belongs to a member of TM's team."""
    tm = await make_user(client, "tm-u@example.com", role_codes=["team_manager"])
    member = await make_user(client, "member-u@example.com", role_codes=["partner"])
    outsider_partner = await make_user(
        client, "outsider-u@example.com", role_codes=["partner"]
    )
    linked_user = await make_user(client, "linked-u@example.com")

    team = (await create_team(client, tm["token"], "User Scope Team")).json()
    assert (await add_member(client, team["id"], member["id"])).status_code == 201

    # Lead assigned to a member, linked to a user (created via service key).
    lead = (
        await client.post(
            "/api/v1/leads",
            json={
                "type": "personal",
                "user_id": linked_user["id"],
                "assigned_user_id": member["id"],
            },
            headers=PROTECTED,
        )
    ).json()

    # TM sees it (assigned to member AND user linked to... member-visible).
    tm_list = await client.get("/api/v1/leads", headers=bearer(tm["token"]))
    assert [l["id"] for l in tm_list.json()] == [lead["id"]]

    # A partner NOT involved sees nothing.
    outsider_list = await client.get(
        "/api/v1/leads", headers=bearer(outsider_partner["token"])
    )
    assert outsider_list.status_code == 200
    assert outsider_list.json() == []


async def test_service_principal_creates_lead_with_null_created_by(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/api/v1/leads", json={"type": "central"}, headers=PROTECTED
    )
    assert response.status_code == 201, response.text
    assert response.json()["created_by"] is None
