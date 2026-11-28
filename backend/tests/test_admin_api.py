"""Web Admin API tests (MVP-007): scoped user list (D-018 interim), user
card aggregation, role assignment (roles:assign, owner only), dashboard
stats scoping."""

import httpx

from conftest import PROTECTED, bearer, make_user


async def create_team(client: httpx.AsyncClient, token: str, name: str = "Admin Team") -> httpx.Response:
    return await client.post("/api/v1/teams", json={"name": name}, headers=bearer(token))


async def add_member(client: httpx.AsyncClient, team_id: int, user_id: int, team_role: str, token: str) -> httpx.Response:
    return await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": user_id, "team_role": team_role},
        headers=bearer(token),
    )


# --- GET /users (list, D-018 interim scoping) ---


async def test_users_list_requires_auth(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/users")).status_code == 401


async def test_users_list_owner_sees_all(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-ul@example.com", role_codes=["owner"])
    u1 = await make_user(client, "u1-ul@example.com", role_codes=["partner"])
    u2 = await make_user(client, "u2-ul@example.com", role_codes=["viewer"])
    resp = await client.get("/api/v1/users", headers=bearer(owner["token"]))
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 3
    ids = [item["id"] for item in data["items"]]
    assert u1["id"] in ids and u2["id"] in ids and owner["id"] in ids
    assert ids == sorted(ids, reverse=True)  # id DESC


async def test_users_list_service_key_sees_all(client: httpx.AsyncClient) -> None:
    await make_user(client, "svc-ul@example.com", role_codes=["partner"])
    resp = await client.get("/api/v1/users", headers=PROTECTED)
    assert resp.status_code == 200
    assert resp.json()["total"] >= 1


async def test_users_list_search_filter(client: httpx.AsyncClient) -> None:
    marker = "needle-ul"
    await make_user(client, f"{marker}@example.com", role_codes=["partner"])
    await make_user(client, "other-ul@example.com", role_codes=["viewer"])
    owner = await make_user(client, "owner-s-ul@example.com", role_codes=["owner"])
    resp = await client.get(
        "/api/v1/users", params={"search": marker}, headers=bearer(owner["token"])
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 1
    assert all("needle-ul" in (item["email"] or "") for item in data["items"])


async def test_users_list_pagination(client: httpx.AsyncClient) -> None:
    await make_user(client, "pg1-ul@example.com", role_codes=["viewer"])
    await make_user(client, "pg2-ul@example.com", role_codes=["viewer"])
    owner = await make_user(client, "owner-pg-ul@example.com", role_codes=["owner"])
    resp = await client.get(
        "/api/v1/users", params={"limit": 1}, headers=bearer(owner["token"])
    )
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["items"]) == 1 and data["total"] >= 2
    assert (await client.get("/api/v1/users", params={"limit": 0}, headers=bearer(owner["token"]))).status_code == 422


async def test_users_list_partner_403(client: httpx.AsyncClient) -> None:
    partner = await make_user(client, "p-ul@example.com", role_codes=["partner"])
    resp = await client.get("/api/v1/users", headers=bearer(partner["token"]))
    assert resp.status_code == 403
    assert "users:read" in resp.json()["detail"]


async def test_users_list_tm_scoped_to_team(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-tm-ul@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-ul@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-tm-ul@example.com", role_codes=["partner"])
    outsider = await make_user(client, "out-tm-ul@example.com", role_codes=["partner"])
    team = await create_team(client, owner["token"])
    assert team.status_code == 201
    assert (await add_member(client, team.json()["id"], tm["id"], "manager", owner["token"])).status_code == 201
    assert (await add_member(client, team.json()["id"], partner["id"], "partner", owner["token"])).status_code == 201

    resp = await client.get("/api/v1/users", headers=bearer(tm["token"]))
    assert resp.status_code == 200
    data = resp.json()
    ids = {item["id"] for item in data["items"]}
    assert {owner["id"], tm["id"], partner["id"]} <= ids
    assert outsider["id"] not in ids


# --- GET /users/{id} (D-018 interim scope) ---


async def test_get_user_tm_scoped(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-gu@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-gu@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-gu@example.com", role_codes=["partner"])
    outsider = await make_user(client, "out-gu@example.com", role_codes=["partner"])
    team = await create_team(client, owner["token"])
    await add_member(client, team.json()["id"], tm["id"], "manager", owner["token"])
    await add_member(client, team.json()["id"], partner["id"], "partner", owner["token"])

    ok = await client.get(f"/api/v1/users/{partner['id']}", headers=bearer(tm["token"]))
    assert ok.status_code == 200 and ok.json()["id"] == partner["id"]
    forbidden = await client.get(
        f"/api/v1/users/{outsider['id']}", headers=bearer(tm["token"])
    )
    assert forbidden.status_code == 403
    assert (
        await client.get(f"/api/v1/users/{partner['id']}", headers=bearer(owner["token"]))
    ).status_code == 200


# --- GET /users/{id}/full (aggregated card) ---


async def test_get_user_full_aggregates(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-full@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-full@example.com", role_codes=["partner"])
    await client.post(
        "/api/v1/teams", json={"name": "Full Team"}, headers=bearer(owner["token"])
    )
    resp = await client.get(
        f"/api/v1/users/{partner['id']}/full", headers=bearer(owner["token"])
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["profile"]["id"] == partner["id"]
    assert "partner" in data["roles"]
    assert data["intents"] == []
    assert data["registration"]["current_status"] == "not_started"
    assert {c["consent_type_code"] for c in data["consents"]} == {
        "marketing_messages",
        "data_processing",
    }
    assert all(c["granted"] is False for c in data["consents"])


async def test_get_user_full_tm_scoped(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-full-s@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-full-s@example.com", role_codes=["team_manager"])
    outsider = await make_user(client, "out-full-s@example.com", role_codes=["partner"])
    team = await create_team(client, owner["token"])
    await add_member(client, team.json()["id"], tm["id"], "manager", owner["token"])
    resp = await client.get(
        f"/api/v1/users/{outsider['id']}/full", headers=bearer(tm["token"])
    )
    assert resp.status_code == 403


async def test_get_user_full_partner_403(client: httpx.AsyncClient) -> None:
    partner = await make_user(client, "p-full2@example.com", role_codes=["partner"])
    resp = await client.get(
        f"/api/v1/users/{partner['id']}/full", headers=bearer(partner["token"])
    )
    assert resp.status_code == 403


# --- Role assignment (roles:assign, owner only) ---


async def test_assign_role_owner(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-ar@example.com", role_codes=["owner"])
    user = await make_user(client, "u-ar@example.com", role_codes=["viewer"])
    resp = await client.post(
        f"/api/v1/users/{user['id']}/roles",
        json={"role_code": "partner"},
        headers=bearer(owner["token"]),
    )
    assert resp.status_code == 201
    assert "partner" in resp.json()["roles"]
    dup = await client.post(
        f"/api/v1/users/{user['id']}/roles",
        json={"role_code": "partner"},
        headers=bearer(owner["token"]),
    )
    assert dup.status_code == 409
    unknown = await client.post(
        f"/api/v1/users/{user['id']}/roles",
        json={"role_code": "no-such-role"},
        headers=bearer(owner["token"]),
    )
    assert unknown.status_code == 422


async def test_assign_role_tm_403(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-ar2@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-ar2@example.com", role_codes=["team_manager"])
    user = await make_user(client, "u-ar2@example.com", role_codes=["viewer"])
    team = await create_team(client, owner["token"])
    await add_member(client, team.json()["id"], tm["id"], "manager", owner["token"])
    resp = await client.post(
        f"/api/v1/users/{user['id']}/roles",
        json={"role_code": "partner"},
        headers=bearer(tm["token"]),
    )
    assert resp.status_code == 403
    assert "roles:assign" in resp.json()["detail"]


async def test_revoke_role(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-rr@example.com", role_codes=["owner"])
    user = await make_user(client, "u-rr@example.com", role_codes=["viewer"])
    assign = await client.post(
        f"/api/v1/users/{user['id']}/roles",
        json={"role_code": "analyst"},
        headers=bearer(owner["token"]),
    )
    assert assign.status_code == 201
    revoke = await client.delete(
        f"/api/v1/users/{user['id']}/roles/analyst", headers=bearer(owner["token"])
    )
    assert revoke.status_code == 200
    assert "analyst" not in revoke.json()["roles"]
    assert (
        await client.delete(
            f"/api/v1/users/{user['id']}/roles/analyst", headers=bearer(owner["token"])
        )
    ).status_code == 404
    assert (
        await client.delete(
            f"/api/v1/users/{user['id']}/roles/no-such", headers=bearer(owner["token"])
        )
    ).status_code == 404


async def test_revoke_own_owner_role_guard(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-guard@example.com", role_codes=["owner"])
    resp = await client.delete(
        f"/api/v1/users/{owner['id']}/roles/owner", headers=bearer(owner["token"])
    )
    assert resp.status_code == 422
    assert "cannot remove own owner role" in resp.json()["detail"]
    # Revoking another user's owner role is fine.
    other = await make_user(client, "owner2-guard@example.com", role_codes=["owner"])
    assert (
        await client.delete(
            f"/api/v1/users/{other['id']}/roles/owner", headers=bearer(owner["token"])
        )
    ).status_code == 200


# --- GET /admin/stats ---


async def test_stats_owner_global(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-st@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-st@example.com", role_codes=["partner"])
    team = await create_team(client, owner["token"], "Stats Team")
    await add_member(client, team.json()["id"], partner["id"], "partner", owner["token"])
    await client.post(
        "/api/v1/leads",
        json={"type": "central"},
        headers=PROTECTED,
    )
    await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": partner["id"]},
        headers=PROTECTED,
    )
    await client.post(
        "/api/v1/links",
        json={"source": "instagram", "referrer_type": "system"},
        headers=bearer(owner["token"]),
    )
    await client.post(
        f"/api/v1/users/{partner['id']}/consultations",
        json={"summary": "stats smoke"},
        headers=bearer(owner["token"]),
    )
    resp = await client.get("/api/v1/admin/stats", headers=bearer(owner["token"]))
    assert resp.status_code == 200
    data = resp.json()
    assert data["scope"] == "global"
    assert data["users_total"] >= 2
    assert data["users_new_7d"] >= 2
    assert data["leads_personal"] >= 1
    assert data["leads_central"] >= 1
    assert data["leads_central_unassigned"] >= 1
    assert data["teams_total"] >= 1
    assert data["share_links_active"] >= 1
    assert data["consultations_total"] >= 1


async def test_stats_tm_scoped(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-st2@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-st2@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-st2@example.com", role_codes=["partner"])
    outsider_partner = await make_user(
        client, "out-st2@example.com", role_codes=["partner"]
    )
    team = await create_team(client, owner["token"], "TM Stats Team")
    await add_member(client, team.json()["id"], tm["id"], "manager", owner["token"])
    await add_member(client, team.json()["id"], partner["id"], "partner", owner["token"])
    # Team-scoped personal lead.
    lead = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": partner["id"]},
        headers=PROTECTED,
    )
    assert lead.status_code == 201
    # Outsider personal lead — must not be counted for the TM.
    await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": outsider_partner["id"]},
        headers=PROTECTED,
    )
    resp = await client.get("/api/v1/admin/stats", headers=bearer(tm["token"]))
    assert resp.status_code == 200
    data = resp.json()
    assert data["scope"] == "team"
    assert data["users_total"] == 3  # owner (team owner) + tm + partner
    assert data["leads_personal"] == 1
    assert data["leads_central"] == 0
    assert data["leads_central_unassigned"] is None


async def test_stats_partner_403(client: httpx.AsyncClient) -> None:
    partner = await make_user(client, "p-st3@example.com", role_codes=["partner"])
    resp = await client.get("/api/v1/admin/stats", headers=bearer(partner["token"]))
    assert resp.status_code == 403
    assert "users:read" in resp.json()["detail"]
