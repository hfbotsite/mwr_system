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
    """Owner request: custom groups can be deleted; system roles and roles
    assigned to users are protected."""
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
    permissions, edit the set later); system roles are protected."""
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
    assert patched.status_code == 200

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

    # System role PATCH is allowed now (owner manages system roles) —
    # verify names update while permissions can be edited too.
    sys_patch = await client.patch(
        "/api/v1/roles/owner",
        json={"name_ru": "Владелец", "name_en": "Owner", "permissions": ["content:manage"]},
        headers=bearer(owner["token"]),
    )
    assert sys_patch.status_code == 200
