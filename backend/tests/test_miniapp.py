"""Mini App tests (MVP-006): server-side initData auth + self-service /me
routes + append-only consents.

The signature in the test fixtures is computed with a known test bot
token following the Telegram Mini Apps algorithm — the same algorithm the
service implements, verified here against an independent reimplementation.
"""

import hashlib
import hmac
import json
import time
import urllib.parse

import httpx
import pytest
from sqlalchemy import func, select

from app.core.config import Settings, get_settings
from app.main import app
from app.models.geo import Country
from app.models.identity import Session, TelegramAccount, User
from app.models.operations import Notification
from app.models.security import Consent
from app.services.miniapp import INVALID_INIT_DATA_DETAIL

from conftest import PROTECTED, bearer, make_user

TEST_BOT_TOKEN = "7000000001:test-miniapp-bot-token"
TG_USER_ID = 777001
OTHER_TG_USER_ID = 777002


def miniapp_settings(**overrides) -> Settings:
    """Deterministic Settings for the miniapp endpoints (env file ignored)."""
    return Settings(_env_file=None, **overrides)


@pytest.fixture
def miniapp_client(client: httpx.AsyncClient) -> httpx.AsyncClient:
    """The shared client with miniapp Settings (bot token) wired in."""
    app.dependency_overrides[get_settings] = lambda: miniapp_settings(
        bot_token=TEST_BOT_TOKEN
    )
    yield client
    app.dependency_overrides.pop(get_settings, None)


def _sign(params: dict[str, str], bot_token: str) -> str:
    """Independent reimplementation of the Telegram initData signature."""
    data_check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(params.items())
    )
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    signature = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256)
    return urllib.parse.urlencode({**params, "hash": signature.hexdigest()})


def build_init_data(
    *,
    user: dict | None = None,
    auth_date: float | None = None,
    bot_token: str = TEST_BOT_TOKEN,
) -> str:
    payload = user or {
        "id": TG_USER_ID,
        "first_name": "Иван",
        "last_name": "Тестов",
        "username": "ivan_tgi",
        "language_code": "ru",
    }
    return _sign(
        {
            "auth_date": str(
                int(time.time()) if auth_date is None else int(auth_date)
            ),
            "query_id": "AAF_testquery",
            "user": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        },
        bot_token,
    )


def tamper_field(init_data: str, field: str, value: str) -> str:
    """Rewrite one initData field while KEEPING the original signature."""
    fields = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    fields[field] = value
    return urllib.parse.urlencode(fields)


async def miniapp_auth(
    client: httpx.AsyncClient, init_data: str
) -> httpx.Response:
    return await client.post("/api/v1/miniapp/auth", json={"init_data": init_data})


# --- initData auth ----------------------------------------------------------


async def test_miniapp_auth_valid_init_data(miniapp_client: httpx.AsyncClient) -> None:
    response = await miniapp_auth(miniapp_client, build_init_data())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["access_token"]
    assert body["expires_at"]
    assert body["user"]["display_name"] == "Иван"
    assert body["user"]["locale"] == "ru"  # from language_code

    profile = await miniapp_client.get(
        "/api/v1/me/profile", headers=bearer(body["access_token"])
    )
    assert profile.status_code == 200, profile.text
    assert profile.json()["id"] == body["user"]["id"]
    assert profile.json()["registration_summary"]["current_status"] == "not_started"


async def test_miniapp_auth_blocked_account_401(
    miniapp_client: httpx.AsyncClient, session_factory
) -> None:
    """D-030: a blocked / archived account gets no Mini App session — the
    same refusal as the Web Admin login; the session issued before the
    block is dead; setting the status back restores access."""
    first = await miniapp_auth(miniapp_client, build_init_data())
    assert first.status_code == 200, first.text
    user_id = first.json()["user"]["id"]

    for value in ("blocked", "archived"):
        async with session_factory() as db:
            user = await db.get(User, user_id)
            user.status = value
            await db.commit()

        response = await miniapp_auth(miniapp_client, build_init_data())
        assert response.status_code == 401, response.text
        # Same detail as for a tampered initData — the account state is not
        # revealed — and no session is issued.
        assert response.json()["detail"] == INVALID_INIT_DATA_DETAIL
        assert "access_token" not in response.json()
        profile = await miniapp_client.get(
            "/api/v1/me/profile", headers=bearer(first.json()["access_token"])
        )
        assert profile.status_code == 401

    async with session_factory() as db:
        user = await db.get(User, user_id)
        user.status = "active"
        await db.commit()
    restored = await miniapp_auth(miniapp_client, build_init_data())
    assert restored.status_code == 200, restored.text


async def test_miniapp_auth_tampered_hash_401(miniapp_client: httpx.AsyncClient) -> None:
    init_data = build_init_data()
    tampered = tamper_field(init_data, "hash", "0" * 64)
    response = await miniapp_auth(miniapp_client, tampered)
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid Telegram initData"


async def test_miniapp_auth_tampered_user_field_401(
    miniapp_client: httpx.AsyncClient,
) -> None:
    """The user payload is modified AFTER signing — signature no longer
    matches → 401 (client data is never trusted)."""
    init_data = build_init_data()
    fields = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    user = json.loads(fields["user"])
    user["id"] = OTHER_TG_USER_ID
    tampered = tamper_field(init_data, "user", json.dumps(user, separators=(",", ":")))
    response = await miniapp_auth(miniapp_client, tampered)
    assert response.status_code == 401


async def test_miniapp_auth_stale_auth_date_401(
    miniapp_client: httpx.AsyncClient,
) -> None:
    stale = time.time() - 86401  # default TTL is 86400
    response = await miniapp_auth(
        miniapp_client, build_init_data(auth_date=stale)
    )
    assert response.status_code == 401


async def test_miniapp_auth_future_auth_date_401(
    miniapp_client: httpx.AsyncClient,
) -> None:
    """auth_date far in the future (beyond the 60s clock-skew allowance)
    is a forged payload → 401 (review MVP-006a)."""
    future = time.time() + 3600
    response = await miniapp_auth(
        miniapp_client, build_init_data(auth_date=future)
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid Telegram initData"


async def test_miniapp_auth_recent_future_auth_date_ok(
    miniapp_client: httpx.AsyncClient,
) -> None:
    """A 30s client/server clock skew is within the 60s allowance → 200."""
    skewed = time.time() + 30
    response = await miniapp_auth(
        miniapp_client, build_init_data(auth_date=skewed)
    )
    assert response.status_code == 200, response.text


async def test_miniapp_auth_non_ascii_hash_401(
    miniapp_client: httpx.AsyncClient,
) -> None:
    """A non-ASCII hash (Cyrillic «библиотека») must be a uniform 401 —
    without the hex-format guard compare_digest(str, str) raises TypeError
    → 500 (review MVP-006a)."""
    tampered = tamper_field(build_init_data(), "hash", "библиотека")
    response = await miniapp_auth(miniapp_client, tampered)
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid Telegram initData"


async def test_miniapp_auth_short_hash_401(
    miniapp_client: httpx.AsyncClient,
) -> None:
    """The hash must be exactly 64 hex characters: 63 → 401."""
    tampered = tamper_field(build_init_data(), "hash", "a" * 63)
    response = await miniapp_auth(miniapp_client, tampered)
    assert response.status_code == 401


async def test_miniapp_auth_disabled_503(client: httpx.AsyncClient) -> None:
    """Empty bot_token → 503 BEFORE any signature work (fail closed)."""
    app.dependency_overrides[get_settings] = lambda: miniapp_settings(bot_token="")
    response = await miniapp_auth(client, build_init_data())
    assert response.status_code == 503, response.text
    assert response.json()["detail"] == "mini app auth is disabled"
    app.dependency_overrides.pop(get_settings, None)


async def test_miniapp_auth_repeat_same_user_new_session(
    miniapp_client: httpx.AsyncClient, session_factory
) -> None:
    """One person — one primary record: repeated auth returns the SAME user
    (no duplicate telegram account) and creates a NEW session."""
    first = await miniapp_auth(miniapp_client, build_init_data())
    assert first.status_code == 200, first.text
    second = await miniapp_auth(miniapp_client, build_init_data())
    assert second.status_code == 200, second.text

    user_id = first.json()["user"]["id"]
    assert second.json()["user"]["id"] == user_id
    assert first.json()["access_token"] != second.json()["access_token"]

    async with session_factory() as session:
        accounts = (
            await session.execute(
                select(func.count())
                .select_from(TelegramAccount)
                .where(TelegramAccount.telegram_user_id == TG_USER_ID)
            )
        ).scalar_one()
        sessions = (
            await session.execute(
                select(func.count())
                .select_from(Session)
                .where(Session.user_id == user_id)
            )
        ).scalar_one()
    assert accounts == 1
    assert sessions == 2


async def test_miniapp_auth_malformed_401(miniapp_client: httpx.AsyncClient) -> None:
    """A syntactically valid query string without a verifiable hash/user."""
    response = await miniapp_auth(miniapp_client, "auth_date=1&user=%7B%7D")
    assert response.status_code == 401


# --- /me/profile + self-target rules ----------------------------------------


async def test_me_profile_self(miniapp_client: httpx.AsyncClient) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    response = await miniapp_client.get("/api/v1/me/profile", headers=bearer(token))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["locale"] == "ru"
    assert body["country_code"] is None
    assert body["intents"] == []
    assert set(body["consents"]) == {"data_processing", "marketing_messages"}
    for item in body["consents"].values():
        assert item["granted"] is False
        assert item["changed_at"] is None


async def test_me_profile_unauthorized_401(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/me/profile")).status_code == 401


async def test_me_profile_service_principal_needs_user_id(
    client: httpx.AsyncClient, miniapp_client: httpx.AsyncClient
) -> None:
    target_id = (
        await miniapp_auth(miniapp_client, build_init_data())
    ).json()["user"]["id"]
    missing = await client.get("/api/v1/me/profile", headers=PROTECTED)
    assert missing.status_code == 422
    ok = await client.get(
        f"/api/v1/me/profile?user_id={target_id}", headers=PROTECTED
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["id"] == target_id


async def test_me_profile_user_foreign_user_id_403(
    client: httpx.AsyncClient, miniapp_client: httpx.AsyncClient
) -> None:
    """A user token may only ever address ITSELF: a foreign user_id is 403
    before the target is resolved (no existence leak)."""
    _mine = await miniapp_auth(miniapp_client, build_init_data())
    other = await make_user(client, "other-mini@example.com")
    token = _mine.json()["access_token"]
    response = await miniapp_client.get(
        f"/api/v1/me/profile?user_id={other['id']}", headers=bearer(token)
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Self-service routes act on the authenticated user only"


# --- PATCH /me ---------------------------------------------------------------


async def test_patch_me_locale(miniapp_client: httpx.AsyncClient) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    response = await miniapp_client.patch(
        "/api/v1/me", json={"locale": "en"}, headers=bearer(token)
    )
    assert response.status_code == 200, response.text
    assert response.json()["locale"] == "en"
    profile = await miniapp_client.get(
        "/api/v1/me/profile", headers=bearer(token)
    )
    assert profile.json()["locale"] == "en"


async def test_patch_me_country(miniapp_client: httpx.AsyncClient) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    response = await miniapp_client.patch(
        "/api/v1/me", json={"country_code": "de"}, headers=bearer(token)
    )
    assert response.status_code == 200, response.text
    assert response.json()["country_code"] == "DE"  # normalized upper-case
    assert response.json()["locale"] == "ru"  # untouched


async def test_patch_me_country_disabled_422(
    miniapp_client: httpx.AsyncClient, session_factory
) -> None:
    async with session_factory() as session:
        country = (
            await session.execute(
                select(Country).where(Country.code == "RU")
            )
        ).scalar_one()
        country.promotion_status = "disabled"
        await session.commit()

    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    disabled = await miniapp_client.patch(
        "/api/v1/me", json={"country_code": "RU"}, headers=bearer(token)
    )
    assert disabled.status_code == 422
    assert disabled.json()["detail"] == "Country is disabled for selection"
    unknown = await miniapp_client.patch(
        "/api/v1/me", json={"country_code": "ZZ"}, headers=bearer(token)
    )
    assert unknown.status_code == 422
    bad_locale = await miniapp_client.patch(
        "/api/v1/me", json={"locale": "de"}, headers=bearer(token)
    )
    assert bad_locale.status_code == 422


async def test_patch_me_foreign_user_id_403(
    client: httpx.AsyncClient, miniapp_client: httpx.AsyncClient
) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    other = await make_user(client, "other-mini2@example.com")
    response = await miniapp_client.patch(
        "/api/v1/me", json={"user_id": other["id"], "locale": "en"}, headers=bearer(token)
    )
    assert response.status_code == 403


async def test_service_principal_patch_me_without_user_id_422(
    client: httpx.AsyncClient,
) -> None:
    response = await client.patch(
        "/api/v1/me", json={"locale": "en"}, headers=PROTECTED
    )
    assert response.status_code == 422


# --- /me/intents -------------------------------------------------------------


async def test_me_intents_declare_source_mini_app(
    client: httpx.AsyncClient, miniapp_client: httpx.AsyncClient
) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    declared = await miniapp_client.post(
        "/api/v1/me/intents",
        json={"intent_code": "travel_user"},
        headers=bearer(token),
    )
    assert declared.status_code == 201, declared.text
    assert declared.json()["source"] == "mini_app"
    assert declared.json()["intent_code"] == "travel_user"

    listed = await miniapp_client.get("/api/v1/me/intents", headers=bearer(token))
    assert listed.status_code == 200, listed.text
    assert [item["intent_code"] for item in listed.json()] == ["travel_user"]
    assert listed.json()[0]["source"] == "mini_app"


async def test_me_intents_unknown_code_422(miniapp_client: httpx.AsyncClient) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    response = await miniapp_client.post(
        "/api/v1/me/intents",
        json={"intent_code": "nonexistent_intent"},
        headers=bearer(token),
    )
    assert response.status_code == 422


async def test_me_intents_foreign_user_id_403(
    client: httpx.AsyncClient, miniapp_client: httpx.AsyncClient
) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    other = await make_user(client, "other-mini3@example.com")
    response = await miniapp_client.post(
        "/api/v1/me/intents",
        json={"intent_code": "travel_user", "user_id": other["id"]},
        headers=bearer(token),
    )
    assert response.status_code == 403


# --- /me/registration + consultations ----------------------------------------


async def test_me_registration_summary(miniapp_client: httpx.AsyncClient) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    response = await miniapp_client.get(
        "/api/v1/me/registration", headers=bearer(token)
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["current_status"] == "not_started"
    assert body["loss_reasons"] == []


async def test_me_consultations_create_and_ack_notification(
    miniapp_client: httpx.AsyncClient, session_factory
) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    profile = await miniapp_client.get("/api/v1/me/profile", headers=bearer(token))
    user_id = profile.json()["id"]
    response = await miniapp_client.post(
        "/api/v1/me/consultations",
        json={"summary": "интересуют направления по Европе"},
        headers=bearer(token),
    )
    assert response.status_code == 201, response.text
    assert response.json()["summary"] == "интересуют направления по Европе"

    async with session_factory() as session:
        pending = (
            await session.execute(
                select(Notification).where(
                    Notification.user_id == user_id,
                    Notification.status == "pending",
                )
            )
        ).scalars().all()
    assert len(pending) == 1  # acknowledgement enqueued for the outbox


async def test_me_consultations_foreign_user_id_403(
    client: httpx.AsyncClient, miniapp_client: httpx.AsyncClient
) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    other = await make_user(client, "other-mini4@example.com")
    response = await miniapp_client.post(
        "/api/v1/me/consultations",
        json={"user_id": other["id"]},
        headers=bearer(token),
    )
    assert response.status_code == 403


# --- Consents ----------------------------------------------------------------


async def test_consents_grant_then_current(miniapp_client: httpx.AsyncClient) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    granted = await miniapp_client.post(
        "/api/v1/me/consents",
        json={"consent_type": "marketing_messages", "granted": True},
        headers=bearer(token),
    )
    assert granted.status_code == 201, granted.text
    assert granted.json()["source"] == "mini_app"

    current = await miniapp_client.get("/api/v1/me/consents", headers=bearer(token))
    body = current.json()
    assert body["marketing_messages"]["granted"] is True
    assert body["marketing_messages"]["changed_at"] is not None
    assert body["data_processing"]["granted"] is False  # no record yet
    assert body["data_processing"]["changed_at"] is None


async def test_consents_revoke_history_append_only(
    miniapp_client: httpx.AsyncClient, session_factory
) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    user_id = (
        await miniapp_client.get("/api/v1/me/profile", headers=bearer(token))
    ).json()["id"]
    for granted in (True, False):
        response = await miniapp_client.post(
            "/api/v1/me/consents",
            json={"consent_type": "marketing_messages", "granted": granted},
            headers=bearer(token),
        )
        assert response.status_code == 201, response.text

    current = (
        await miniapp_client.get("/api/v1/me/consents", headers=bearer(token))
    ).json()
    # Acceptance scenario ТЗ §7.2-16: the revocation is the current state.
    assert current["marketing_messages"]["granted"] is False
    assert current["marketing_messages"]["changed_at"] is not None

    async with session_factory() as session:
        rows = (
            await session.execute(
                select(Consent)
                .where(
                    Consent.user_id == user_id,
                    Consent.consent_type_code == "marketing_messages",
                )
                .order_by(Consent.id)
            )
        ).scalars().all()
    assert len(rows) == 2  # append-only: nothing was updated in place
    assert [row.granted for row in rows] == [True, False]

    # No UPDATE/DELETE endpoints exist for the append-only history.
    assert (
        await miniapp_client.put(
            "/api/v1/me/consents",
            json={"consent_type": "marketing_messages", "granted": True},
            headers=bearer(token),
        )
    ).status_code == 405
    assert (
        await miniapp_client.delete("/api/v1/me/consents", headers=bearer(token))
    ).status_code == 405


async def test_consents_revoke_without_prior_grant(
    miniapp_client: httpx.AsyncClient,
) -> None:
    """A revocation without any prior grant row is still accepted and
    recorded (the refusal itself is a fact — ТЗ §7.2-16)."""
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    response = await miniapp_client.post(
        "/api/v1/me/consents",
        json={"consent_type": "data_processing", "granted": False},
        headers=bearer(token),
    )
    assert response.status_code == 201, response.text
    current = (
        await miniapp_client.get("/api/v1/me/consents", headers=bearer(token))
    ).json()
    assert current["data_processing"]["granted"] is False
    assert current["data_processing"]["changed_at"] is not None


async def test_consents_unknown_type_422(miniapp_client: httpx.AsyncClient) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    response = await miniapp_client.post(
        "/api/v1/me/consents",
        json={"consent_type": "newsletter", "granted": True},
        headers=bearer(token),
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "Unknown consent type"


async def test_consents_service_principal_records_bot_source(
    client: httpx.AsyncClient, miniapp_client: httpx.AsyncClient
) -> None:
    target_id = (
        await miniapp_auth(miniapp_client, build_init_data())
    ).json()["user"]["id"]
    response = await client.post(
        "/api/v1/me/consents",
        json={"user_id": target_id, "consent_type": "data_processing", "granted": True},
        headers=PROTECTED,
    )
    assert response.status_code == 201, response.text
    assert response.json()["source"] == "bot"


async def test_staff_get_user_consents_with_scope(
    client: httpx.AsyncClient, miniapp_client: httpx.AsyncClient
) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    user_id = (
        await miniapp_client.get("/api/v1/me/profile", headers=bearer(token))
    ).json()["id"]
    await miniapp_client.post(
        "/api/v1/me/consents",
        json={"consent_type": "marketing_messages", "granted": True},
        headers=bearer(token),
    )

    owner = await make_user(client, "owner-mini@example.com", role_codes=["owner"])
    allowed = await client.get(
        f"/api/v1/users/{user_id}/consents", headers=bearer(owner["token"])
    )
    assert allowed.status_code == 200, allowed.text
    body = allowed.json()
    assert body["user_id"] == user_id
    assert body["consents"]["marketing_messages"]["granted"] is True
    assert [row["granted"] for row in body["history"]] == [True]

    # analyst holds funnel:read but no per-user CRM scope → 403
    analyst = await make_user(client, "analyst-mini@example.com", role_codes=["analyst"])
    denied = await client.get(
        f"/api/v1/users/{user_id}/consents", headers=bearer(analyst["token"])
    )
    assert denied.status_code == 403

    # viewer lacks funnel:read entirely → 403 (permission)
    viewer = await make_user(client, "viewer-mini@example.com", role_codes=["viewer"])
    no_permission = await client.get(
        f"/api/v1/users/{user_id}/consents", headers=bearer(viewer["token"])
    )
    assert no_permission.status_code == 403
    assert no_permission.json()["detail"] == "Permission required: funnel:read"


# --- /me/countries (self-service picker) -------------------------------------


async def test_me_countries_approved_only(miniapp_client: httpx.AsyncClient) -> None:
    token = (await miniapp_auth(miniapp_client, build_init_data())).json()[
        "access_token"
    ]
    response = await miniapp_client.get("/api/v1/me/countries", headers=bearer(token))
    assert response.status_code == 200, response.text
    countries = response.json()
    codes = {c["code"] for c in countries}
    assert {"RU", "DE", "AE"} <= codes
    for entry in countries:
        assert set(entry) == {"code", "name_en", "name_ru"}
