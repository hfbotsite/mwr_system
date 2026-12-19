"""Session authentication tests (ACCESS_CONTROL.md, MVP-001b).

Covers login/logout/me, expiry, revocation, RBAC 403 and the continued
service-key access for internal services.
"""

from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select

from app.core.security import hash_password, hash_token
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
    """Bot users have no password; login refuses with the unified 401 detail."""
    async with session_factory() as db:
        db.add(User(email="bot-user@example.com", display_name="Bot user"))
        await db.commit()

    response = await login(client, "bot-user@example.com", "some-password")
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password"


async def test_login_inactive_user_unified_401(
    client: httpx.AsyncClient, session_factory
) -> None:
    """A non-active account with a correct password gets the same unified
    401 (review MVP-002a) — no separate message for blocked accounts."""
    async with session_factory() as db:
        db.add(
            User(
                email="blocked@example.com",
                display_name="Blocked",
                password_hash=hash_password("blocked-password-1"),
                status="blocked",
            )
        )
        await db.commit()

    response = await login(client, "blocked@example.com", "blocked-password-1")
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password"


async def test_login_401_detail_is_uniform_across_failure_kinds(
    client: httpx.AsyncClient, session_factory
) -> None:
    """Unknown email, no password, wrong password and inactive account all
    produce byte-identical 401 details (no account enumeration)."""
    async with session_factory() as db:
        db.add(
            User(email="bot2@example.com", display_name="Bot 2")
        )  # no password
        db.add(
            User(
                email="inactive@example.com",
                display_name="Inactive",
                password_hash=hash_password("inactive-password-1"),
                status="suspended",
            )
        )
        await db.commit()
    owner_id, _ = await create_test_owner(
        session_factory, "uniform-owner@example.com", "uniform-password-1"
    )

    wrong_pw = await login(client, "uniform-owner@example.com", "wrong-password")
    unknown = await login(client, "ghost-uniform@example.com", "whatever")
    no_password = await login(client, "bot2@example.com", "some-password")
    inactive = await login(client, "inactive@example.com", "inactive-password-1")

    details = {r.json()["detail"] for r in (wrong_pw, unknown, no_password, inactive)}
    assert details == {"Invalid email or password"}
    assert all(r.status_code == 401 for r in (wrong_pw, unknown, no_password, inactive))
    assert owner_id  # owner exists and could log in (covered in happy path)


async def test_dummy_password_hash_is_valid_pbkdf2() -> None:
    """The anti-timing constant must be a real PBKDF2 hash so the dummy
    verification cost matches a real one."""
    from app.api.v1.auth import DUMMY_PASSWORD_HASH
    from app.core.security import verify_password

    parts = DUMMY_PASSWORD_HASH.split("$")
    assert parts[0] == "pbkdf2_sha256"
    assert int(parts[1]) >= 600_000
    assert not verify_password("anything-real", DUMMY_PASSWORD_HASH)


async def test_login_pbkdf2_runs_in_threadpool(
    client: httpx.AsyncClient,
    session_factory,
    monkeypatch,
) -> None:
    """PBKDF2 verification must go through run_in_threadpool (review
    MVP-002a), including the dummy verification for unknown emails."""
    import app.api.v1.auth as auth_module
    from starlette.concurrency import run_in_threadpool as real_run

    calls: list[str] = []

    async def spy(func, *args, **kwargs):
        calls.append(func.__name__)
        return await real_run(func, *args, **kwargs)

    monkeypatch.setattr(auth_module, "run_in_threadpool", spy)

    await create_test_owner(session_factory, OWNER_EMAIL, OWNER_PASSWORD)
    ok = await login(client, OWNER_EMAIL, OWNER_PASSWORD)
    assert ok.status_code == 200
    assert "verify_password" in calls

    calls.clear()
    ghost = await login(client, "ghost-tp@example.com", "whatever")
    assert ghost.status_code == 401
    assert calls == ["verify_password"]  # dummy verification ran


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
            "roles:read", "roles:assign", "users:read", "users:write",
            "teams:read", "teams:manage",
            "leads:read", "leads:create", "leads:assign", "leads:delete",
            "funnel:read", "funnel:write",
            "registrations:read", "registrations:verify",
            "links:manage", "countries:read", "countries:manage",
            "notifications:send",
            "content:read", "content:manage", "content:publish",
            "analytics:read",
            "ai_pipeline:manage",  # D-079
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


async def test_non_bearer_authorization_scheme_never_falls_back_to_service_key(
    client: httpx.AsyncClient,
) -> None:
    """A present Authorization header with a non-bearer scheme must 401
    immediately — even with a VALID X-Internal-Key (review MVP-002a)."""
    response = await client.get(
        "/api/v1/roles",
        headers={"Authorization": "Basic Zm9v", **PROTECTED},
    )
    assert response.status_code == 401

    # 'Bearer' without a token is likewise a hard 401, no service fallback.
    empty_bearer = await client.get(
        "/api/v1/roles",
        headers={"Authorization": "Bearer", **PROTECTED},
    )
    assert empty_bearer.status_code == 401

    # The internal key alone still authenticates (unchanged behaviour).
    key_only = await client.get("/api/v1/roles", headers=PROTECTED)
    assert key_only.status_code == 200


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

    # D-018 interim scoping (MVP-007): a team_manager sees profiles of users
    # of his managed teams only — put the target into the TM's team.
    owner_created = await client.post(
        "/api/v1/users",
        json={
            "email": "owner-tm-read@example.com",
            "password": "owner-password-123",
            "role_codes": ["owner"],
        },
        headers=PROTECTED,
    )
    assert owner_created.status_code == 201
    owner_token = (
        await login(client, "owner-tm-read@example.com", "owner-password-123")
    ).json()["access_token"]
    team = await client.post(
        "/api/v1/teams", json={"name": "TM Read Team"}, headers=bearer(owner_token)
    )
    assert team.status_code == 201
    assert (
        await client.post(
            f"/api/v1/teams/{team.json()['id']}/members",
            json={"user_id": target["id"], "team_role": "manager"},
            headers=bearer(owner_token),
        )
    ).status_code == 201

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
