"""Notification outbox tests (MVP-004): enqueue via API, permissions,
ensure_user_access scoping, history."""

import httpx

from conftest import PROTECTED, bearer, make_user


async def create_team(client, token, name="Team N"):
    return await client.post("/api/v1/teams", json={"name": name}, headers=bearer(token))


async def add_member(client, token, team_id, user_id, team_role="partner"):
    return await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": user_id, "team_role": team_role},
        headers=bearer(token),
    )


async def test_notifications_require_auth(client: httpx.AsyncClient) -> None:
    assert (
        await client.post("/api/v1/notifications/send", json={"user_id": 1, "text": "x"})
    ).status_code == 401
    assert (await client.get("/api/v1/users/1/notifications")).status_code == 401


async def test_send_permission_matrix(client: httpx.AsyncClient) -> None:
    """notifications:send = owner/TM only (matrix v4)."""
    owner = await make_user(client, "owner-notif@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-notif@example.com", role_codes=["partner"])
    analyst = await make_user(client, "a-notif@example.com", role_codes=["analyst"])

    payload = {"user_id": partner["id"], "text": "Ваш запрос принят"}
    assert (
        await client.post("/api/v1/notifications/send", json=payload,
                          headers=bearer(partner["token"]))
    ).status_code == 403
    assert (
        await client.post("/api/v1/notifications/send", json=payload,
                          headers=bearer(analyst["token"]))
    ).status_code == 403
    ok = await client.post(
        "/api/v1/notifications/send", json=payload, headers=bearer(owner["token"])
    )
    assert ok.status_code == 201, ok.text
    body = ok.json()
    assert body["user_id"] == int(partner["id"])
    assert body["status"] == "pending"
    assert body["error"] is None
    assert body["sent_at"] is None


async def test_send_requires_existing_user(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-notif-404@example.com", role_codes=["owner"])
    missing = await client.post(
        "/api/v1/notifications/send",
        json={"user_id": 999999, "text": "hi"},
        headers=bearer(owner["token"]),
    )
    assert missing.status_code == 404


async def test_send_text_validation(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-notif-val@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-notif-val@example.com", role_codes=["partner"])
    empty = await client.post(
        "/api/v1/notifications/send",
        json={"user_id": partner["id"], "text": ""},
        headers=bearer(owner["token"]),
    )
    assert empty.status_code == 422
    too_long = await client.post(
        "/api/v1/notifications/send",
        json={"user_id": partner["id"], "text": "x" * 4001},
        headers=bearer(owner["token"]),
    )
    assert too_long.status_code == 422


async def test_send_scoped_by_ensure_user_access(
    client: httpx.AsyncClient,
) -> None:
    """team_manager may notify only users of his own teams (server-side)."""
    tm = await make_user(client, "tm-notif@example.com", role_codes=["team_manager"])
    member = await make_user(client, "member-notif@example.com", role_codes=["partner"])
    stranger = await make_user(client, "stranger-notif@example.com", role_codes=["viewer"])

    team = await create_team(client, tm["token"])
    assert team.status_code == 201
    added = await add_member(client, tm["token"], team.json()["id"], member["id"])
    assert added.status_code == 201

    outside = await client.post(
        "/api/v1/notifications/send",
        json={"user_id": stranger["id"], "text": "hello stranger"},
        headers=bearer(tm["token"]),
    )
    assert outside.status_code == 403
    assert outside.json()["detail"] == "Access to this user's CRM data is denied"

    inside = await client.post(
        "/api/v1/notifications/send",
        json={"user_id": member["id"], "text": "hello member"},
        headers=bearer(tm["token"]),
    )
    assert inside.status_code == 201


async def test_notification_history_and_scope(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-hist@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-hist@example.com", role_codes=["partner"])
    stranger = await make_user(client, "stranger-hist@example.com", role_codes=["viewer"])

    for text in ("first", "second"):
        created = await client.post(
            "/api/v1/notifications/send",
            json={"user_id": partner["id"], "text": text},
            headers=bearer(owner["token"]),
        )
        assert created.status_code == 201

    history = await client.get(
        f"/api/v1/users/{partner['id']}/notifications",
        headers=bearer(owner["token"]),
    )
    assert history.status_code == 200
    rows = history.json()
    assert [row["text"] for row in rows] == ["first", "second"]
    assert all(row["status"] == "pending" for row in rows)

    # partner has no notifications:send → 403 even on his own history
    assert (
        await client.get(
            f"/api/v1/users/{partner['id']}/notifications",
            headers=bearer(partner["token"]),
        )
    ).status_code == 403
    # owner may read any user's history; stranger's history is empty
    stranger_history = await client.get(
        f"/api/v1/users/{stranger['id']}/notifications",
        headers=bearer(owner["token"]),
    )
    assert stranger_history.status_code == 200
    assert stranger_history.json() == []
    assert (
        await client.get(
            "/api/v1/users/999999/notifications", headers=bearer(owner["token"])
        )
    ).status_code == 404
