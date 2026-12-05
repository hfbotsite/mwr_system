"""Team endpoints tests: CRUD, scoping by role, member management (MVP-002)."""

import httpx

from conftest import PROTECTED, bearer, make_user


async def create_team(client, token, name="Team", owner_user_id=None):
    payload: dict = {"name": name}
    if owner_user_id is not None:
        payload["owner_user_id"] = owner_user_id
    return await client.post("/api/v1/teams", json=payload, headers=bearer(token))


async def test_teams_require_auth(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/teams")).status_code == 401
    assert (await client.post("/api/v1/teams", json={"name": "X"})).status_code == 401


async def test_partner_cannot_create_team_403(client: httpx.AsyncClient) -> None:
    partner = await make_user(client, "p-teams@example.com", role_codes=["partner"])
    response = await create_team(client, partner["token"])
    assert response.status_code == 403
    assert response.json()["detail"] == "Permission required: teams:manage"


async def test_owner_creates_team_and_becomes_owner_user(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-teams@example.com", role_codes=["owner"])
    response = await create_team(client, owner["token"], "Alpha Team")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "Alpha Team"
    assert body["owner_user_id"] == owner["id"]
    assert body["created_at"] is not None and body["updated_at"] is not None

    # Detail view exposes members (empty right after creation).
    detail = await client.get(f"/api/v1/teams/{body['id']}", headers=bearer(owner["token"]))
    assert detail.status_code == 200
    assert detail.json()["members"] == []


async def test_list_teams_owner_sees_all_others_see_own(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-list@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-list@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-list@example.com", role_codes=["partner"])
    stranger = await make_user(client, "stranger-list@example.com")

    for name in ("Team A", "Team B"):
        assert (await create_team(client, owner["token"], name)).status_code == 201

    owner_list = await client.get("/api/v1/teams", headers=bearer(owner["token"]))
    assert owner_list.status_code == 200
    assert [t["name"] for t in owner_list.json()] == ["Team A", "Team B"]

    # team_manager: only teams where he holds team_role='manager' — none yet.
    tm_list = await client.get("/api/v1/teams", headers=bearer(tm["token"]))
    assert tm_list.status_code == 200
    assert tm_list.json() == []

    # partner: only teams he is a member of — none yet.
    partner_list = await client.get("/api/v1/teams", headers=bearer(partner["token"]))
    assert partner_list.status_code == 200
    assert partner_list.json() == []

    # plain user with teams:read? viewer has it; a user without roles has no
    # teams:read at all.
    stranger_list = await client.get("/api/v1/teams", headers=bearer(stranger["token"]))
    assert stranger_list.status_code == 403


async def test_team_manager_sees_only_managed_teams(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-mng@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-mng@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-mng@example.com", role_codes=["partner"])

    team_a = (await create_team(client, owner["token"], "Team A")).json()
    team_b = (await create_team(client, owner["token"], "Team B")).json()
    # TM manages team A; partner is a plain member of team B.
    assert (
        await client.post(
            f"/api/v1/teams/{team_a['id']}/members",
            json={"user_id": tm["id"], "team_role": "manager"},
            headers=PROTECTED,
        )
    ).status_code == 201
    assert (
        await client.post(
            f"/api/v1/teams/{team_b['id']}/members",
            json={"user_id": partner["id"], "team_role": "partner"},
            headers=PROTECTED,
        )
    ).status_code == 201

    tm_list = await client.get("/api/v1/teams", headers=bearer(tm["token"]))
    assert [t["name"] for t in tm_list.json()] == ["Team A"]

    partner_list = await client.get("/api/v1/teams", headers=bearer(partner["token"]))
    assert [t["name"] for t in partner_list.json()] == ["Team B"]


async def test_get_team_detail_scopes(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-det@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-det@example.com", role_codes=["partner"])
    stranger = await make_user(client, "stranger-det@example.com", role_codes=["viewer"])

    team = (await create_team(client, owner["token"], "Detail Team")).json()
    assert (
        await client.post(
            f"/api/v1/teams/{team['id']}/members",
            json={"user_id": partner["id"], "team_role": "partner"},
            headers=PROTECTED,
        )
    ).status_code == 201

    as_owner = await client.get(f"/api/v1/teams/{team['id']}", headers=bearer(owner["token"]))
    assert as_owner.status_code == 200
    assert [m["user_id"] for m in as_owner.json()["members"]] == [partner["id"]]

    as_member = await client.get(f"/api/v1/teams/{team['id']}", headers=bearer(partner["token"]))
    assert as_member.status_code == 200
    assert as_member.json()["name"] == "Detail Team"

    as_stranger = await client.get(f"/api/v1/teams/{team['id']}", headers=bearer(stranger["token"]))
    assert as_stranger.status_code == 403

    missing = await client.get("/api/v1/teams/999999", headers=bearer(owner["token"]))
    assert missing.status_code == 404


async def test_add_members_only_team_owner_or_project_owner(
    client: httpx.AsyncClient,
) -> None:
    team_owner_user = await make_user(client, "owner-add@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-add@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-add@example.com", role_codes=["partner"])

    # Team created by a team_manager: he is the team's owning user.
    team = (await create_team(client, tm["token"], "TM Team")).json()

    # Project owner (owner role) may add members to any team.
    ok = await client.post(
        f"/api/v1/teams/{team['id']}/members",
        json={"user_id": partner["id"], "team_role": "partner"},
        headers=bearer(team_owner_user["token"]),
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["team_role"] == "partner"
    assert ok.json()["joined_at"] is not None

    # The team's owning user (team_manager) may add members — but NOT the
    # project owner (D-039: owner cannot be a team member), so a regular
    # user is added instead.
    member2 = await make_user(client, "p-add2@example.com", role_codes=["partner"])
    ok2 = await client.post(
        f"/api/v1/teams/{team['id']}/members",
        json={"user_id": member2["id"], "team_role": "manager"},
        headers=bearer(tm["token"]),
    )
    assert ok2.status_code == 201, ok2.text
    owner_member = await client.post(
        f"/api/v1/teams/{team['id']}/members",
        json={"user_id": team_owner_user["id"], "team_role": "manager"},
        headers=bearer(tm["token"]),
    )
    assert owner_member.status_code == 409

    # A partner (even a member) may not.
    denied = await client.post(
        f"/api/v1/teams/{team['id']}/members",
        json={"user_id": partner["id"], "team_role": "manager"},
        headers=bearer(partner["token"]),
    )
    assert denied.status_code == 403


async def test_add_member_duplicate_409(client: httpx.AsyncClient) -> None:
    tm = await make_user(client, "tm-dup@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-dup@example.com", role_codes=["partner"])
    team = (await create_team(client, tm["token"], "Dup Team")).json()
    first = await client.post(
        f"/api/v1/teams/{team['id']}/members",
        json={"user_id": partner["id"], "team_role": "partner"},
        headers=bearer(tm["token"]),
    )
    assert first.status_code == 201
    second = await client.post(
        f"/api/v1/teams/{team['id']}/members",
        json={"user_id": partner["id"], "team_role": "manager"},
        headers=bearer(tm["token"]),
    )
    assert second.status_code == 409
    assert "already a member" in second.json()["detail"]


async def test_add_member_validation_errors(client: httpx.AsyncClient) -> None:
    tm = await make_user(client, "tm-val@example.com", role_codes=["team_manager"])
    team = (await create_team(client, tm["token"], "Val Team")).json()

    bad_role = await client.post(
        f"/api/v1/teams/{team['id']}/members",
        json={"user_id": tm["id"], "team_role": "owner"},
        headers=bearer(tm["token"]),
    )
    assert bad_role.status_code == 422

    unknown_user = await client.post(
        f"/api/v1/teams/{team['id']}/members",
        json={"user_id": 999999, "team_role": "partner"},
        headers=bearer(tm["token"]),
    )
    assert unknown_user.status_code == 422

    missing_team = await client.post(
        "/api/v1/teams/999999/members",
        json={"user_id": tm["id"], "team_role": "partner"},
        headers=bearer(tm["token"]),
    )
    assert missing_team.status_code == 404


async def test_service_principal_creates_team_with_body_owner(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-svc@example.com", role_codes=["owner"])
    # With owner_user_id from the body.
    with_owner = await client.post(
        "/api/v1/teams",
        json={"name": "Bot Team", "owner_user_id": owner["id"]},
        headers=PROTECTED,
    )
    assert with_owner.status_code == 201, with_owner.text
    assert with_owner.json()["owner_user_id"] == owner["id"]

    # Without owner_user_id: nullable (assignment happens later).
    without_owner = await client.post(
        "/api/v1/teams", json={"name": "Bot Team 2"}, headers=PROTECTED
    )
    assert without_owner.status_code == 201, without_owner.text
    assert without_owner.json()["owner_user_id"] is None

    # Unknown owner_user_id → 422.
    bad = await client.post(
        "/api/v1/teams",
        json={"name": "Bad", "owner_user_id": 999999},
        headers=PROTECTED,
    )
    assert bad.status_code == 422


async def test_owner_cannot_be_team_member(client: httpx.AsyncClient) -> None:
    """D-039 (owner decision): the project owner stands above the team
    hierarchy — adding an owner to a team is rejected with 409 (regular
    users are still addable)."""
    owner = await make_user(client, "owner-memb@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-memb@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-memb@example.com", role_codes=["partner"])
    team = await create_team(client, owner["token"], "Membership Team")
    team_id = team.json()["id"]

    ok = await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": partner["id"], "team_role": "partner"},
        headers=bearer(owner["token"]),
    )
    assert ok.status_code == 201

    denied = await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": owner["id"], "team_role": "partner"},
        headers=bearer(owner["token"]),
    )
    assert denied.status_code == 409
    assert "owner" in denied.json()["detail"]

    # TM cannot bypass the rule either
    # TM does not own this team → deterministic 403 before any rule check
    denied_tm = await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": owner["id"], "team_role": "partner"},
        headers=bearer(tm["token"]),
    )
    assert denied_tm.status_code == 403


async def test_users_list_includes_teams(client: httpx.AsyncClient) -> None:
    """D-039: GET /users rows carry current team memberships
    (team_id/name/team_role); users without a team get an empty list."""
    owner = await make_user(client, "owner-uteam@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-uteam@example.com", role_codes=["partner"])
    team = await create_team(client, owner["token"], "UTeam")
    team_id = team.json()["id"]
    add = await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": partner["id"], "team_role": "partner"},
        headers=bearer(owner["token"]),
    )
    assert add.status_code == 201

    listed = await client.get("/api/v1/users", headers=bearer(owner["token"]))
    assert listed.status_code == 200
    by_id = {u["id"]: u for u in listed.json()["items"]}
    assert by_id[partner["id"]]["teams"] == [
        {"team_id": team_id, "name": "UTeam", "team_role": "partner"}
    ]
    assert by_id[owner["id"]]["teams"] == []
