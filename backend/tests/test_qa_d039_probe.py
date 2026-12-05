"""QA probes for D-039 (owner not a team member + «Команда» column data).

Independent QA verification — supplements tests/test_crm_teams.py with the
edge scenarios: service-principal path, remove/re-add, multi-team ordering,
pagination, filter composition, empty-page query suppression, PATCH edge,
owner full-manage regression, cross-team visibility note.
"""

import httpx
from sqlalchemy import event

from conftest import PROTECTED, bearer, make_user


async def _create_team(client, token, name):
    resp = await client.post("/api/v1/teams", json={"name": name}, headers=bearer(token))
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _add_member(client, headers, team_id, user_id, team_role="partner"):
    return await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": user_id, "team_role": team_role},
        headers=headers,
    )


async def test_service_principal_cannot_add_owner(client):
    """(b) The D-039 rule applies on the trusted-service path too."""
    owner = await make_user(client, "owner-svc39@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-svc39@example.com", role_codes=["partner"])
    team = await _create_team(client, owner["token"], "Svc39 Team")

    denied = await _add_member(client, PROTECTED, team["id"], owner["id"])
    assert denied.status_code == 409, denied.text
    assert denied.json()["detail"] == "Project owner cannot be a team member"

    # Regression: the service path still adds non-owners.
    ok = await _add_member(client, PROTECTED, team["id"], partner["id"])
    assert ok.status_code == 201, ok.text


async def test_mixed_role_with_owner_rejected(client):
    """Negative: a target holding owner among several roles is rejected."""
    owner = await make_user(client, "owner-mix39@example.com", role_codes=["owner"])
    hybrid = await make_user(
        client, "hybrid39@example.com", role_codes=["partner", "owner"]
    )
    team = await _create_team(client, owner["token"], "Mix39 Team")
    resp = await _add_member(client, bearer(owner["token"]), team["id"], hybrid["id"])
    assert resp.status_code == 409, resp.text


async def test_remove_member_then_readd(client):
    """(c) Removing a member then re-adding works; rule does not block
    non-owners; owner retains manage rights on a team he does not own."""
    owner = await make_user(client, "owner-re39@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-re39@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-re39@example.com", role_codes=["partner"])
    team = await _create_team(client, tm["token"], "Re39 Team")  # TM-owned team

    first = await _add_member(client, bearer(tm["token"]), team["id"], partner["id"])
    assert first.status_code == 201, first.text

    # Owner (not the team owner) removes the member — full manage rights.
    removed = await client.delete(
        f"/api/v1/teams/{team['id']}/members/{partner['id']}",
        headers=bearer(owner["token"]),
    )
    assert removed.status_code == 200, removed.text

    detail = await client.get(
        f"/api/v1/teams/{team['id']}", headers=bearer(owner["token"])
    )
    assert [m["user_id"] for m in detail.json()["members"]] == []

    listed = await client.get("/api/v1/users", headers=bearer(owner["token"]))
    by_id = {u["id"]: u for u in listed.json()["items"]}
    assert by_id[partner["id"]]["teams"] == []

    # Re-add works (by the TM team owner and by the project owner).
    readd = await _add_member(
        client, bearer(tm["token"]), team["id"], partner["id"], "manager"
    )
    assert readd.status_code == 201, readd.text
    assert readd.json()["team_role"] == "manager"
    readd2 = await client.delete(
        f"/api/v1/teams/{team['id']}/members/{partner['id']}",
        headers=bearer(tm["token"]),
    )
    assert readd2.status_code == 200
    readd3 = await _add_member(
        client, bearer(owner["token"]), team["id"], partner["id"]
    )
    assert readd3.status_code == 201, readd3.text


async def test_users_teams_multi_team_sorted_by_name(client):
    """(d) A user in several teams: both teams returned, sorted by name
    (creation order deliberately reversed vs alphabetical)."""
    owner = await make_user(client, "owner-mt39@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-mt39@example.com", role_codes=["partner"])
    zeta = await _create_team(client, owner["token"], "Zeta Team")
    alpha = await _create_team(client, owner["token"], "Alpha Team")
    assert (
        await _add_member(client, bearer(owner["token"]), zeta["id"], partner["id"])
    ).status_code == 201
    assert (
        await _add_member(
            client, bearer(owner["token"]), alpha["id"], partner["id"], "manager"
        )
    ).status_code == 201

    listed = await client.get("/api/v1/users", headers=bearer(owner["token"]))
    assert listed.status_code == 200
    by_id = {u["id"]: u for u in listed.json()["items"]}
    assert by_id[partner["id"]]["teams"] == [
        {"team_id": alpha["id"], "name": "Alpha Team", "team_role": "manager"},
        {"team_id": zeta["id"], "name": "Zeta Team", "team_role": "partner"},
    ]


async def test_users_teams_pagination(client):
    """(d) Offset pagination keeps the teams field correct per row."""
    owner = await make_user(client, "owner-pg39@example.com", role_codes=["owner"])
    p1 = await make_user(client, "p-pg39-1@example.com", role_codes=["partner"])
    p2 = await make_user(client, "p-pg39-2@example.com", role_codes=["partner"])
    p3 = await make_user(client, "p-pg39-3@example.com", role_codes=["partner"])
    team = await _create_team(client, owner["token"], "Pg39 Team")
    assert (
        await _add_member(client, bearer(owner["token"]), team["id"], p2["id"])
    ).status_code == 201

    page1 = (
        await client.get(
            "/api/v1/users?limit=2&offset=0", headers=bearer(owner["token"])
        )
    ).json()
    page2 = (
        await client.get(
            "/api/v1/users?limit=2&offset=2", headers=bearer(owner["token"])
        )
    ).json()
    page3 = (
        await client.get(
            "/api/v1/users?limit=2&offset=4", headers=bearer(owner["token"])
        )
    ).json()
    assert page1["total"] == page2["total"] == 4  # owner + 3 partners
    rows = {u["id"]: u for u in page1["items"] + page2["items"] + page3["items"]}
    assert set(rows) == {owner["id"], p1["id"], p2["id"], p3["id"]}
    assert rows[p2["id"]]["teams"] == [
        {"team_id": team["id"], "name": "Pg39 Team", "team_role": "partner"}
    ]
    assert rows[p1["id"]]["teams"] == []
    assert rows[p3["id"]]["teams"] == []
    assert rows[owner["id"]]["teams"] == []


async def test_users_teams_filters_compose(client, session):
    """(d) search / country_code / verification_status filters keep the
    teams field present and correct."""
    from app.models.registration import RegistrationVerification

    owner = await make_user(client, "owner-fc39@example.com", role_codes=["owner"])
    p1 = await make_user(client, "p-fc39-1@example.com", role_codes=["partner"])
    p2 = await make_user(client, "p-fc39-2@example.com", role_codes=["partner"])
    team = await _create_team(client, owner["token"], "Fc39 Team")
    assert (
        await _add_member(client, bearer(owner["token"]), team["id"], p1["id"])
    ).status_code == 201

    # p1 → RU + awaiting_confirmation; p2 → no country, confirmed.
    from sqlalchemy import select

    from app.models.identity import User

    for uid, cc in ((p1["id"], "RU"), (p2["id"], None)):
        await session.execute(
            User.__table__.update().where(User.__table__.c.id == uid).values(
                country_code=cc
            )
        )
    session.add_all([
        RegistrationVerification(user_id=p1["id"], status="awaiting_confirmation"),
        RegistrationVerification(user_id=p2["id"], status="registration_confirmed"),
    ])
    await session.commit()

    expected_p1 = [{"team_id": team["id"], "name": "Fc39 Team", "team_role": "partner"}]

    by_search = await client.get(
        "/api/v1/users?search=p-fc39-1", headers=bearer(owner["token"])
    )
    assert by_search.status_code == 200
    items = by_search.json()["items"]
    assert [u["id"] for u in items] == [p1["id"]]
    assert items[0]["teams"] == expected_p1

    by_country = await client.get(
        "/api/v1/users?country_code=ru", headers=bearer(owner["token"])
    )
    assert by_country.status_code == 200
    items = by_country.json()["items"]
    assert [u["id"] for u in items] == [p1["id"]]
    assert items[0]["teams"] == expected_p1

    by_verification = await client.get(
        "/api/v1/users?verification_status=awaiting_confirmation",
        headers=bearer(owner["token"]),
    )
    assert by_verification.status_code == 200
    items = by_verification.json()["items"]
    assert [u["id"] for u in items] == [p1["id"]]
    assert items[0]["teams"] == expected_p1

    combined = await client.get(
        "/api/v1/users?country_code=RU&search=p-fc39&verification_status=awaiting_confirmation",
        headers=bearer(owner["token"]),
    )
    assert combined.status_code == 200
    items = combined.json()["items"]
    assert [u["id"] for u in items] == [p1["id"]]
    assert items[0]["teams"] == expected_p1


async def test_empty_page_skips_membership_query(client, engine):
    """(e) When the page has no users, no team_memberships query runs."""
    owner = await make_user(client, "owner-eq39@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-eq39@example.com", role_codes=["partner"])
    team = await _create_team(client, owner["token"], "Eq39 Team")
    assert (
        await _add_member(client, bearer(owner["token"]), team["id"], partner["id"])
    ).status_code == 201

    statements: list[str] = []

    def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", before_cursor_execute)
    try:
        # Positive control: a non-empty page MUST query team_memberships.
        statements.clear()
        ok = await client.get("/api/v1/users", headers=bearer(owner["token"]))
        assert ok.status_code == 200
        assert any("team_memberships" in s for s in statements), (
            "positive control failed: membership query missing on a non-empty page"
        )

        # Empty result page (search matches nothing) → no membership query.
        statements.clear()
        empty = await client.get(
            "/api/v1/users?search=zzz-no-such-user", headers=bearer(owner["token"])
        )
        assert empty.status_code == 200
        assert empty.json() == {"total": 0, "items": []}
        assert not any("team_memberships" in s for s in statements), (
            "membership query executed for an empty page"
        )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", before_cursor_execute)


async def test_patch_member_role_no_owner_exposure(client):
    """Edge probe: PATCH only rewrites an EXISTING membership; it cannot
    attach the owner to a team (404 membership not found)."""
    owner = await make_user(client, "owner-pt39@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-pt39@example.com", role_codes=["partner"])
    team = await _create_team(client, owner["token"], "Pt39 Team")
    assert (
        await _add_member(client, bearer(owner["token"]), team["id"], partner["id"])
    ).status_code == 201

    patched = await client.patch(
        f"/api/v1/teams/{team['id']}/members/{partner['id']}",
        json={"team_role": "manager"},
        headers=bearer(owner["token"]),
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["team_role"] == "manager"

    owner_patch = await client.patch(
        f"/api/v1/teams/{team['id']}/members/{owner['id']}",
        json={"team_role": "manager"},
        headers=bearer(owner["token"]),
    )
    assert owner_patch.status_code == 404, owner_patch.text

    bad = await client.patch(
        f"/api/v1/teams/{team['id']}/members/{partner['id']}",
        json={"team_role": "owner"},
        headers=bearer(owner["token"]),
    )
    assert bad.status_code == 422


async def test_owner_manages_all_teams_unchanged(client):
    """(i) Regression: the owner still reads and manages teams he neither
    owns nor belongs to (can_manage_team_members unchanged)."""
    owner = await make_user(client, "owner-mg39@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-mg39@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-mg39@example.com", role_codes=["partner"])
    team = await _create_team(client, tm["token"], "Mg39 Team")

    detail = await client.get(
        f"/api/v1/teams/{team['id']}", headers=bearer(owner["token"])
    )
    assert detail.status_code == 200

    ok = await _add_member(client, bearer(owner["token"]), team["id"], partner["id"])
    assert ok.status_code == 201

    removed = await client.delete(
        f"/api/v1/teams/{team['id']}/members/{partner['id']}",
        headers=bearer(owner["token"]),
    )
    assert removed.status_code == 200


async def test_tm_sees_other_team_names_of_scoped_users(client):
    """Documented behaviour note: a team_manager's /users scope includes the
    FULL membership list of his users — including teams he does not manage."""
    owner = await make_user(client, "owner-x39@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-x39@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-x39@example.com", role_codes=["partner"])
    team_a = await _create_team(client, tm["token"], "X39 Team A")
    team_b = await _create_team(client, owner["token"], "X39 Team B")
    assert (
        await _add_member(client, bearer(tm["token"]), team_a["id"], partner["id"])
    ).status_code == 201
    assert (
        await _add_member(client, bearer(owner["token"]), team_b["id"], partner["id"])
    ).status_code == 201

    listed = await client.get("/api/v1/users", headers=bearer(tm["token"]))
    assert listed.status_code == 200
    by_id = {u["id"]: u for u in listed.json()["items"]}
    names = sorted(t["name"] for t in by_id[partner["id"]]["teams"])
    assert names == ["X39 Team A", "X39 Team B"]

    # And the TM cannot read the other team's detail endpoint itself.
    detail_b = await client.get(
        f"/api/v1/teams/{team_b['id']}", headers=bearer(tm["token"])
    )
    assert detail_b.status_code == 403


async def test_no_delete_team_endpoint(client):
    """Cascade probe: teams cannot be deleted over the API at all; RESTRICT
    FKs are unchanged (no model changes in the diff)."""
    owner = await make_user(client, "owner-del39@example.com", role_codes=["owner"])
    team = await _create_team(client, owner["token"], "Del39 Team")
    resp = await client.delete(
        f"/api/v1/teams/{team['id']}", headers=bearer(owner["token"])
    )
    assert resp.status_code == 405, resp.text
