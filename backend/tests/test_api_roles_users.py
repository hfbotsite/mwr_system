"""API v1 tests: internal-key auth, roles listing, user create/read."""

import httpx

from conftest import bearer, make_user

from app.core.config import get_settings
from app.models.identity import Interest

PROTECTED = {"X-Internal-Key": get_settings().internal_api_key}


async def test_roles_requires_internal_key(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/roles")
    assert response.status_code == 401


async def test_create_user_hashes_password_in_threadpool(
    client: httpx.AsyncClient, monkeypatch
) -> None:
    """PBKDF2 hashing on user creation must run via run_in_threadpool, not
    on the event loop (review MVP-002a)."""
    import app.api.v1.users as users_module
    from starlette.concurrency import run_in_threadpool as real_run

    calls: list[str] = []

    async def spy(func, *args, **kwargs):
        calls.append(func.__name__)
        return await real_run(func, *args, **kwargs)

    monkeypatch.setattr(users_module, "run_in_threadpool", spy)

    response = await client.post(
        "/api/v1/users",
        json={"email": "threadpool@example.com", "password": "tp-password-1",
              "display_name": "TP"},
        headers=PROTECTED,
    )
    assert response.status_code == 201, response.text
    assert "hash_password" in calls


async def test_roles_wrong_key_rejected(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/roles", headers={"X-Internal-Key": "wrong"})
    assert response.status_code == 401


async def test_roles_with_key_returns_seven_roles(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/roles", headers=PROTECTED)
    assert response.status_code == 200
    payload = response.json()
    assert len(payload) == 7
    codes = {item["code"] for item in payload}
    assert codes == {
        "owner",
        "team_manager",
        "partner",
        "sales_manager",
        "content_manager",
        "analyst",
        "viewer",
    }
    owner = next(item for item in payload if item["code"] == "owner")
    assert owner["code"] == "owner" and owner["name_ru"] == "Владелец"
    tm = next(item for item in payload if item["code"] == "team_manager")
    assert tm["code"] == "team_manager" and tm["name_ru"] == "Руководитель команды"
    sm = next(item for item in payload if item["code"] == "sales_manager")
    assert sm["name_ru"] == "Руководитель продаж"
    cm = next(item for item in payload if item["code"] == "content_manager")
    assert cm["name_ru"] == "Контент-менеджер"


async def test_create_and_get_user_happy_path(
    client: httpx.AsyncClient, session_factory
) -> None:
    # interests table is intentionally NOT seeded (comes with Intent Detection);
    # provide a reference row so the interest code is valid.
    async with session_factory() as db:
        db.add(Interest(code="travel", name_en="Travel", name_ru="Путешествия"))
        await db.commit()

    payload = {
        "email": "happy@example.com",
        "display_name": "Happy Path",
        "locale": "ru",
        "country_code": "RU",
        "telegram_account": {
            "telegram_user_id": 777_001,
            "username": "happy",
            "first_name": "Happy",
            "language_code": "ru",
        },
        "role_codes": ["owner", "partner"],
        "interests": [{"code": "travel", "source": "bot"}],
    }
    response = await client.post("/api/v1/users", json=payload, headers=PROTECTED)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["email"] == "happy@example.com"
    assert body["display_name"] == "Happy Path"
    assert body["locale"] == "ru"
    assert body["status"] == "active"
    assert body["telegram_accounts"][0]["telegram_user_id"] == 777_001
    # TelegramAccountOut schema (MVP-001b): full out-bound representation.
    assert body["telegram_accounts"][0] == {
        "telegram_user_id": 777_001,
        "username": "happy",
        "first_name": "Happy",
        "last_name": None,
        "language_code": "ru",
        "is_primary": True,
        "authenticated_at": None,
    }
    assert sorted(body["roles"]) == ["owner", "partner"]
    assert body["interests"] == ["travel"]

    fetched = await client.get(f"/api/v1/users/{body['id']}", headers=PROTECTED)
    assert fetched.status_code == 200
    assert fetched.json() == body


async def test_get_user_not_found(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/users/999999", headers=PROTECTED)
    assert response.status_code == 404


async def test_create_user_unknown_interest_returns_422(
    client: httpx.AsyncClient,
) -> None:
    payload = {
        "display_name": "Bad Interest",
        "interests": [{"code": "no_such_interest"}],
    }
    response = await client.post("/api/v1/users", json=payload, headers=PROTECTED)
    assert response.status_code == 422
    assert "no_such_interest" in response.text


async def test_create_user_unknown_role_returns_422(client: httpx.AsyncClient) -> None:
    payload = {"display_name": "Bad Role", "role_codes": ["superadmin"]}
    response = await client.post("/api/v1/users", json=payload, headers=PROTECTED)
    assert response.status_code == 422


async def test_create_user_duplicate_telegram_id_returns_409(
    client: httpx.AsyncClient,
) -> None:
    payload = {"telegram_account": {"telegram_user_id": 555_100}}
    first = await client.post("/api/v1/users", json=payload, headers=PROTECTED)
    assert first.status_code == 201
    second = await client.post("/api/v1/users", json=payload, headers=PROTECTED)
    assert second.status_code == 409


async def test_post_users_requires_internal_key(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/v1/users", json={"display_name": "X"})
    assert response.status_code == 401


async def test_create_user_email_stored_lowercase(
    client: httpx.AsyncClient,
) -> None:
    """Review MVP-001 P2: emails are normalized to lowercase on create."""
    response = await client.post(
        "/api/v1/users",
        json={"email": "User@X.COM", "display_name": "Upper Case"},
        headers=PROTECTED,
    )
    assert response.status_code == 201, response.text
    assert response.json()["email"] == "user@x.com"


async def test_create_role_and_list(client: httpx.AsyncClient) -> None:
    """Owner request: create an organizational role/group (owner only,
    no permissions attached) and see it in the roles list."""
    owner = await make_user(client, "owner-cr@example.com", role_codes=["owner"])
    created = await client.post(
        "/api/v1/roles",
        json={"code": "regional-manager", "name_ru": "Региональный менеджер",
              "name_en": "Regional manager"},
        headers=bearer(owner["token"]),
    )
    assert created.status_code == 201, created.text
    assert created.json()["code"] == "regional-manager"

    dup = await client.post(
        "/api/v1/roles",
        json={"code": "regional-manager", "name_ru": "Дубль",
              "name_en": "Dup"},
        headers=bearer(owner["token"]),
    )
    assert dup.status_code == 409

    partner = await make_user(client, "p-cr@example.com", role_codes=["partner"])
    denied = await client.post(
        "/api/v1/roles",
        json={"code": "another-group", "name_ru": "X", "name_en": "X"},
        headers=bearer(partner["token"]),
    )
    assert denied.status_code == 403

    lst = await client.get("/api/v1/roles", headers=bearer(owner["token"]))
    assert any(r["code"] == "regional-manager" for r in lst.json())


async def test_delete_role(client: httpx.AsyncClient) -> None:
    """Owner request: custom groups and system roles can be deleted; the
    owner role and roles assigned to users are protected."""
    owner = await make_user(client, "owner-del@example.com", role_codes=["owner"])
    created = await client.post(
        "/api/v1/roles",
        json={"code": "temp-group", "name_ru": "Временная группа",
              "name_en": "Temp group"},
        headers=bearer(owner["token"]),
    )
    assert created.status_code == 201

    # System role is protected.
    sys_del = await client.delete(
        "/api/v1/roles/owner", headers=bearer(owner["token"])
    )
    assert sys_del.status_code == 409

    # Role assigned to a user is protected.
    user = await client.post(
        "/api/v1/users",
        json={"email": "u-del@example.com", "display_name": "U",
              "role_codes": ["temp-group"]},
        headers=PROTECTED,
    )
    assert user.status_code == 201
    assigned_del = await client.delete(
        "/api/v1/roles/temp-group", headers=bearer(owner["token"])
    )
    assert assigned_del.status_code == 409

    # Remove the role from the user -> deletion works.
    await client.delete(
        f"/api/v1/users/{user.json()['id']}/roles/temp-group",
        headers=bearer(owner["token"]),
    )
    ok = await client.delete(
        "/api/v1/roles/temp-group", headers=bearer(owner["token"])
    )
    assert ok.status_code == 200
    lst = await client.get("/api/v1/roles", headers=bearer(owner["token"]))
    assert all(r["code"] != "temp-group" for r in lst.json())


async def test_role_permissions_management(client: httpx.AsyncClient) -> None:
    """Owner request: custom groups can carry permissions (create with
    permissions, edit the set later); system roles are editable too."""
    owner = await make_user(client, "owner-perm@example.com", role_codes=["owner"])
    perms = await client.get("/api/v1/permissions", headers=bearer(owner["token"]))
    assert perms.status_code == 200
    assert "content:manage" in perms.json()

    created = await client.post(
        "/api/v1/roles",
        json={
            "code": "regional-manager",
            "name_ru": "Региональный менеджер",
            "name_en": "Regional manager",
            "permissions": ["content:read", "content:manage"],
        },
        headers=bearer(owner["token"]),
    )
    assert created.status_code == 201

    unknown = await client.post(
        "/api/v1/roles",
        json={"code": "bad-perm", "name_ru": "X", "name_en": "X",
              "permissions": ["nope:nope"]},
        headers=bearer(owner["token"]),
    )
    assert unknown.status_code == 422

    # Update the permission set of a custom role.
    patched = await client.patch(
        "/api/v1/roles/regional-manager",
        json={"name_ru": "Региональный менеджер", "name_en": "Regional manager",
              "permissions": ["content:read"]},
        headers=bearer(owner["token"]),
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["is_system"] is False
    assert patched.json()["permissions"] == ["content:read"]

    # User with this role gets exactly the attached permissions.
    user = await client.post(
        "/api/v1/users",
        json={"email": "rm@example.com", "display_name": "RM",
              "password": "demo-password-1",
              "role_codes": ["regional-manager"]},
        headers=PROTECTED,
    )
    assert user.status_code == 201
    tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "rm@example.com", "password": "demo-password-1"},
        )
    ).json()["access_token"]
    me = await client.get("/api/v1/auth/me", headers=bearer(tok))
    assert "regional-manager" in me.json()["roles"]
    perms_me = me.json()["permissions"]
    assert "content:read" in perms_me and "content:manage" not in perms_me

    # System roles stay editable for the owner (D-032) — except `owner`,
    # which is covered by test_owner_role_permissions_are_protected.
    sys_patch = await client.patch(
        "/api/v1/roles/viewer",
        json={
            "name_ru": "Наблюдатель",
            "name_en": "Viewer",
            "permissions": ["content:read"],
        },
        headers=bearer(owner["token"]),
    )
    assert sys_patch.status_code == 200, sys_patch.text
    assert sys_patch.json()["is_system"] is True
    assert sys_patch.json()["permissions"] == ["content:read"]


async def test_owner_role_permissions_are_protected(client: httpx.AsyncClient) -> None:
    """D-032: the owner role may not lose a permission it holds — without
    ``roles:assign`` on it nobody could restore the matrix through the API
    and the Web Admin would be locked out."""
    owner = await make_user(client, "owner-prot@example.com", role_codes=["owner"])
    headers = bearer(owner["token"])
    all_perms = (await client.get("/api/v1/permissions", headers=headers)).json()
    assert len(all_perms) >= 2

    async def owner_permissions() -> set[str]:
        lst = await client.get("/api/v1/roles", headers=headers)
        return set(next(r for r in lst.json() if r["code"] == "owner")["permissions"])

    assert await owner_permissions() == set(all_perms)

    # Stripping rights — down to one permission, or to none — is refused.
    for reduced in (["content:manage"], []):
        response = await client.patch(
            "/api/v1/roles/owner",
            json={"name_ru": "Владелец", "name_en": "Owner", "permissions": reduced},
            headers=headers,
        )
        assert response.status_code == 409, response.text
    assert await owner_permissions() == set(all_perms)
    # The rejected requests changed nothing else either.
    owner_row = next(
        r for r in (await client.get("/api/v1/roles", headers=headers)).json()
        if r["code"] == "owner"
    )
    assert owner_row["name_ru"] == "Владелец"

    # The owner keeps full control after the attempt.
    created = await client.post(
        "/api/v1/roles",
        json={"code": "still-in-control", "name_ru": "Контроль", "name_en": "Control"},
        headers=headers,
    )
    assert created.status_code == 201, created.text

    # Renaming is fine as long as every held permission stays.
    renamed = await client.patch(
        "/api/v1/roles/owner",
        json={
            "name_ru": "Владелец проекта",
            "name_en": "Project owner",
            "permissions": all_perms,
        },
        headers=headers,
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name_ru"] == "Владелец проекта"
    assert set(renamed.json()["permissions"]) == set(all_perms)
    assert await owner_permissions() == set(all_perms)


async def test_role_payload_limits(client: httpx.AsyncClient) -> None:
    """Role names are String(64) and the permission list is capped: an
    oversized value is refused by validation (422) instead of failing on
    PostgreSQL or in the ``IN (...)`` query."""
    owner = await make_user(client, "owner-lim@example.com", role_codes=["owner"])
    headers = bearer(owner["token"])

    long_name = await client.patch(
        "/api/v1/roles/viewer",
        json={"name_ru": "Н" * 65, "name_en": "Viewer", "permissions": ["funnel:read"]},
        headers=headers,
    )
    assert long_name.status_code == 422, long_name.text

    long_list = await client.post(
        "/api/v1/roles",
        json={
            "code": "wide-role",
            "name_ru": "Роль",
            "name_en": "Role",
            "permissions": ["funnel:read"] * 65,
        },
        headers=headers,
    )
    assert long_list.status_code == 422, long_list.text


async def test_set_user_status_lifecycle(client: httpx.AsyncClient) -> None:
    """Owner request (D-030): active / blocked / archived. A blocked or
    archived account loses its session and cannot log in; setting the status
    back to active restores access."""
    owner = await make_user(client, "owner-st@example.com", role_codes=["owner"])
    target = await make_user(client, "target-st@example.com", role_codes=["partner"])
    url = f"/api/v1/users/{target['id']}/status"

    for value in ("blocked", "archived"):
        response = await client.patch(
            url, json={"status": value}, headers=bearer(owner["token"])
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"user_id": target["id"], "status": value}
        # The existing session stops resolving; login is refused.
        me = await client.get("/api/v1/auth/me", headers=bearer(target["token"]))
        assert me.status_code == 401
        login = await client.post(
            "/api/v1/auth/login",
            json={"email": "target-st@example.com", "password": "crm-password-1"},
        )
        assert login.status_code == 401

    lst = await client.get("/api/v1/users", headers=bearer(owner["token"]))
    row = next(u for u in lst.json()["items"] if u["id"] == target["id"])
    assert row["status"] == "archived"

    restored = await client.patch(
        url, json={"status": "active"}, headers=bearer(owner["token"])
    )
    assert restored.status_code == 200
    # Sessions are revoked, not suspended: the token issued before the
    # block stays dead after the status returns to active.
    old_session = await client.get(
        "/api/v1/auth/me", headers=bearer(target["token"])
    )
    assert old_session.status_code == 401
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "target-st@example.com", "password": "crm-password-1"},
    )
    assert login.status_code == 200
    fresh = await client.get(
        "/api/v1/auth/me", headers=bearer(login.json()["access_token"])
    )
    assert fresh.status_code == 200


async def test_set_user_status_guards(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-sg@example.com", role_codes=["owner"])
    target = await make_user(client, "target-sg@example.com", role_codes=["partner"])
    url = f"/api/v1/users/{target['id']}/status"

    # No credentials.
    anonymous = await client.patch(url, json={"status": "blocked"})
    assert anonymous.status_code == 401

    # Without users:write (partner holds neither users:read nor users:write).
    denied = await client.patch(
        url, json={"status": "blocked"}, headers=bearer(target["token"])
    )
    assert denied.status_code == 403

    # Unknown status value.
    bad = await client.patch(
        url, json={"status": "suspended"}, headers=bearer(owner["token"])
    )
    assert bad.status_code == 422

    # Unknown user.
    missing = await client.patch(
        "/api/v1/users/999999/status",
        json={"status": "blocked"},
        headers=bearer(owner["token"]),
    )
    assert missing.status_code == 404

    # Service principal (internal key) is trusted — no self-guard applies.
    service = await client.patch(
        url, json={"status": "blocked"}, headers=PROTECTED
    )
    assert service.status_code == 200, service.text

    # Lockout guard: own account cannot be blocked or archived...
    for value in ("blocked", "archived"):
        own = await client.patch(
            f"/api/v1/users/{owner['id']}/status",
            json={"status": value},
            headers=bearer(owner["token"]),
        )
        assert own.status_code == 422
    # ...while "active" on the own account is a harmless no-op.
    own_active = await client.patch(
        f"/api/v1/users/{owner['id']}/status",
        json={"status": "active"},
        headers=bearer(owner["token"]),
    )
    assert own_active.status_code == 200
    still_active = await client.get("/api/v1/auth/me", headers=bearer(owner["token"]))
    assert still_active.status_code == 200


async def test_set_user_status_scoped_for_non_owner_with_users_write(
    client: httpx.AsyncClient,
) -> None:
    """users:write can be attached to any role through the UI: a non-owner
    holding it may change statuses only inside the D-018 profile scope."""
    owner = await make_user(client, "owner-sc@example.com", role_codes=["owner"])
    created = await client.post(
        "/api/v1/roles",
        json={
            "code": "status-admin",
            "name_ru": "Статусы",
            "name_en": "Status admin",
            "permissions": ["users:write"],
        },
        headers=bearer(owner["token"]),
    )
    assert created.status_code == 201, created.text
    helper = await make_user(
        client, "helper-sc@example.com", role_codes=["status-admin"]
    )
    target = await make_user(client, "target-sc@example.com", role_codes=["partner"])

    denied = await client.patch(
        f"/api/v1/users/{target['id']}/status",
        json={"status": "blocked"},
        headers=bearer(helper["token"]),
    )
    assert denied.status_code == 403
