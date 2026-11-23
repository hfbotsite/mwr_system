"""Session authentication tests (ACCESS_CONTROL.md, MVP-001b).

Covers login/logout/me, expiry, revocation, RBAC 403 and the continued
service-key access for internal services.
"""

from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select

from app.core.security import hash_token
from app.models.identity import Session, User

from conftest import PROTECTED, bearer, create_test_owner, login

OWNER_EMAIL = "owner@example.com"
OWNER_PASSWORD = "owner-password-1"


async def test_login_happy_path_returns_token(
    client: httpx.AsyncClient, session_factory
) -> None:
    await create_test_owner(session_factory, OWNER_EMAIL, OWNER_PASSWORD)

    response = await login(client, OWNER_EMAIL, OWNER_PASSWORD)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"access_token", "expires_at"}
    assert isinstance(body["access_token"], str) and len(body["access_token"]) >= 32

    expires_at = datetime.fromisoformat(body["expires_at"])
    now = datetime.now(timezone.utc)
    ttl = expires_at - now
    assert timedelta(days=6, hours=23) < ttl <= timedelta(days=7, minutes=5)


async def test_login_email_case_insensitive(
    client: httpx.AsyncClient, session_factory
) -> None:
    await create_test_owner(
        session_factory, "Mixed@Case.COM", "owner-password-1"
    )
    for attempt in ("mixed@case.com", "MIXED@CASE.COM", "  mixed@case.com "):
        response = await login(client, attempt, "owner-password-1")
        assert response.status_code == 200, (attempt, response.text)


async def test_login_wrong_password_401(
    client: httpx.AsyncClient, session_factory
) -> None:
    await create_test_owner(session_factory, OWNER_EMAIL, OWNER_PASSWORD)
    response = await login(client, OWNER_EMAIL, "wrong-password")
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password"


async def test_login_unknown_email_401(client: httpx.AsyncClient) -> None:
    response = await login(client, "ghost@example.com", "whatever-password")
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password"


async def test_login_user_without_password_401(
    client: httpx.AsyncClient, session_factory
) -> None:
    """Bot users have no password; login must refuse with a dedicated detail."""
    async with session_factory() as db:
        db.add(User(email="bot-user@example.com", display_name="Bot user"))
        await db.commit()

    response = await login(client, "bot-user@example.com", "some-password")
    assert response.status_code == 401
    assert response.json()["detail"] == "no password set"


async def test_login_password_not_stored_raw(
    client: httpx.AsyncClient, session_factory
) -> None:
    """Only the sha256(token) digest is persisted, never the raw token."""
    owner_id, _ = await create_test_owner(session_factory, OWNER_EMAIL, OWNER_PASSWORD)
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD},
        headers={"user-agent": "pytest-agent/1.0"},
    )
    assert response.status_code == 200
    token = response.json()["access_token"]

    async with session_factory() as db:
        rows = (await db.execute(select(Session).where(Session.user_id == owner_id)))
        row = rows.scalars().one()
    assert row.token_hash == hash_token(token)
    assert token not in row.token_hash
    assert row.revoked_at is None
    assert row.user_agent == "pytest-agent/1.0"


async def test_auth_me_returns_roles_and_permissions(
    client: httpx.AsyncClient, session_factory
) -> None:
    owner_id, owner_email = await create_test_owner(
        session_factory, OWNER_EMAIL, OWNER_PASSWORD
    )
    token = (await login(client, OWNER_EMAIL, OWNER_PASSWORD)).json()["access_token"]

    response = await client.get("/api/v1/auth/me", headers=bearer(token))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == owner_id
    assert body["email"] == owner_email
    assert body["roles"] == ["owner"]
    assert body["permissions"] == sorted(
        [
            "roles:read", "users:read", "users:write",
            "teams:read", "teams:manage",
            "leads:read", "leads:create", "leads:assign",
            "funnel:read", "funnel:write",
        ]
    )


async def test_auth_me_without_token_401(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/auth/me")
    assert response.status_code == 401


async def test_auth_me_with_garbage_token_401(client: httpx.AsyncClient) -> None:
    response = await client.get(
        "/api/v1/auth/me", headers=bearer("not-a-real-token")
    )
    assert response.status_code == 401


async def test_logout_revokes_session(
    client: httpx.AsyncClient, session_factory
) -> None:
    await create_test_owner(session_factory, OWNER_EMAIL, OWNER_PASSWORD)
    token = (await login(client, OWNER_EMAIL, OWNER_PASSWORD)).json()["access_token"]

    response = await client.post("/api/v1/auth/logout", headers=bearer(token))
    assert response.status_code == 200, response.text

    # The same token must now be rejected everywhere.
    me_again = await client.get("/api/v1/auth/me", headers=bearer(token))
    assert me_again.status_code == 401
    roles_again = await client.get("/api/v1/roles", headers=bearer(token))
    assert roles_again.status_code == 401

    async with session_factory() as db:
        rows = (await db.execute(select(Session)))
        row = rows.scalars().one()
    assert row.revoked_at is not None


async def test_expired_session_rejected_401(
    client: httpx.AsyncClient, session_factory
) -> None:
    """A session row expired in the past (inserted directly) must give 401."""
    owner_id, _ = await create_test_owner(session_factory, OWNER_EMAIL, OWNER_PASSWORD)
    expired_token = "expired-raw-token"
    async with session_factory() as db:
        db.add(
            Session(
                user_id=owner_id,
                token_hash=hash_token(expired_token),
                expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
            )
        )
        await db.commit()

    response = await client.get("/api/v1/auth/me", headers=bearer(expired_token))
    assert response.status_code == 401
    users = await client.get(f"/api/v1/users/{owner_id}", headers=bearer(expired_token))
    assert users.status_code == 401


async def test_user_without_permissions_gets_403(
    client: httpx.AsyncClient, session_factory
) -> None:
    """A logged-in user without CRM permissions is 403, not 401/200."""
    payload = {
        "email": "plain@example.com",
        "password": "plain-password-1",
        "display_name": "Plain User",
    }
    created = await client.post("/api/v1/users", json=payload, headers=PROTECTED)
    assert created.status_code == 201, created.text

    token = (await login(client, "plain@example.com", "plain-password-1")).json()[
        "access_token"
    ]

    users = await client.get("/api/v1/users/1", headers=bearer(token))
    assert users.status_code == 403
    assert users.json()["detail"] == "Permission required: users:read"

    roles = await client.get("/api/v1/roles", headers=bearer(token))
    assert roles.status_code == 403
    assert roles.json()["detail"] == "Permission required: roles:read"

    write = await client.post("/api/v1/users", json={"display_name": "No"}, headers=bearer(token))
    assert write.status_code == 403
    assert write.json()["detail"] == "Permission required: users:write"


async def test_team_manager_can_read_but_not_write(
    client: httpx.AsyncClient, session_factory
) -> None:
    payload = {
        "email": "tm@example.com",
        "password": "tm-password-123",
        "role_codes": ["team_manager"],
    }
    created = await client.post("/api/v1/users", json=payload, headers=PROTECTED)
    assert created.status_code == 201, created.text
    target = created.json()

    token = (await login(client, "tm@example.com", "tm-password-123")).json()[
        "access_token"
    ]

    roles = await client.get("/api/v1/roles", headers=bearer(token))
    assert roles.status_code == 200

    fetched = await client.get(f"/api/v1/users/{target['id']}", headers=bearer(token))
    assert fetched.status_code == 200

    write = await client.post("/api/v1/users", json={"display_name": "X"}, headers=bearer(token))
    assert write.status_code == 403
    assert write.json()["detail"] == "Permission required: users:write"


async def test_service_key_still_grants_full_access(
    client: httpx.AsyncClient,
) -> None:
    """Internal services (bot/workers) keep the trusted service principal."""
    roles = await client.get("/api/v1/roles", headers=PROTECTED)
    assert roles.status_code == 200
    created = await client.post(
        "/api/v1/users", json={"display_name": "Service Bot"}, headers=PROTECTED
    )
    assert created.status_code == 201
    fetched = await client.get(
        f"/api/v1/users/{created.json()['id']}", headers=PROTECTED
    )
    assert fetched.status_code == 200
    # The service principal has no personal profile.
    me = await client.get("/api/v1/auth/me", headers=PROTECTED)
    assert me.status_code == 403
