"""Intent API tests (MVP-005): public reference readable by any authorized
principal; per-user intents behind funnel:read + row-level scoping."""

import httpx

from app.bot.services import classify_message
from app.services.intents import set_ai_result_review, set_user_intent

from conftest import PROTECTED, bearer, make_user


EXPECTED_INTENT_CODES = {
    "travel_user",
    "club_membership",
    "passive_income",
    "business_opportunity",
    "personal_consultation",
}


async def test_intents_reference_service_principal(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/intents", headers=PROTECTED)
    assert response.status_code == 200, response.text
    codes = {item["code"] for item in response.json()}
    assert codes == EXPECTED_INTENT_CODES
    for item in response.json():
        assert item["name_en"] and item["name_ru"]


async def test_intents_reference_any_logged_in_principal(
    client: httpx.AsyncClient,
) -> None:
    """No CRM permission needed: analyst (funnel:read only... actually
    analyst HAS funnel:read) — use content_manager, who holds roles:read
    only: the reference is public to every authorized principal."""
    viewer = await make_user(
        client, "viewer-int@example.com", role_codes=["content_manager"]
    )
    response = await client.get("/api/v1/intents", headers=bearer(viewer["token"]))
    assert response.status_code == 200, response.text
    assert {item["code"] for item in response.json()} == EXPECTED_INTENT_CODES


async def test_intents_reference_unauthorized_401(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/intents")).status_code == 401


async def test_user_intents_owner_empty(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-int@example.com", role_codes=["owner"])
    target = await make_user(client, "target-int@example.com")
    response = await client.get(
        f"/api/v1/users/{target['id']}/intents", headers=bearer(owner["token"])
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user_id"] == target["id"]
    assert body["items"] == []
    assert body["last_ai_review"] is None


async def test_user_intents_items_and_review(
    client: httpx.AsyncClient, session_factory
) -> None:
    """End-to-end: bot fixation + proposal review visible through the API."""
    owner = await make_user(client, "owner-int2@example.com", role_codes=["owner"])
    target = await make_user(client, "target-int2@example.com")

    async with session_factory() as session:
        classification = await classify_message(
            session,
            user_id=int(target["id"]),
            message_text="хочу путешествовать дёшево",
            language="ru",
        )
        assert classification.proposed is True
        listed = await client.get(
            f"/api/v1/users/{target['id']}/intents", headers=bearer(owner["token"])
        )
        body = listed.json()
        assert body["items"] == []  # proposal alone fixes NOTHING
        assert body["last_ai_review"]["review_status"] == "pending"

        await set_user_intent(
            session, int(target["id"]), classification.intent_code, source="bot"
        )
        await set_ai_result_review(
            session, classification.ai_result_id, "confirmed", user_id=int(target["id"])
        )

    listed = await client.get(
        f"/api/v1/users/{target['id']}/intents", headers=bearer(owner["token"])
    )
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert [item["intent_code"] for item in body["items"]] == ["travel_user"]
    assert body["items"][0]["source"] == "bot"
    assert body["items"][0]["name_ru"] == "Путешествия"
    assert body["last_ai_review"]["review_status"] == "confirmed"


async def test_user_intents_analyst_403(client: httpx.AsyncClient) -> None:
    """analyst holds funnel:read for the REFERENCE but no per-user CRM
    access (access.py): 403 before scoping even matters."""
    analyst = await make_user(client, "analyst-int@example.com", role_codes=["analyst"])
    target = await make_user(client, "target-int3@example.com")
    denied = await client.get(
        f"/api/v1/users/{target['id']}/intents", headers=bearer(analyst["token"])
    )
    assert denied.status_code == 403


async def test_user_intents_without_permission_403(client: httpx.AsyncClient) -> None:
    viewer = await make_user(client, "viewer-int2@example.com", role_codes=["viewer"])
    target = await make_user(client, "target-int4@example.com")
    denied = await client.get(
        f"/api/v1/users/{target['id']}/intents", headers=bearer(viewer["token"])
    )
    assert denied.status_code == 403
    assert denied.json()["detail"] == "Permission required: funnel:read"


async def test_user_intents_unknown_user_404(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-int3@example.com", role_codes=["owner"])
    assert (
        await client.get(
            "/api/v1/users/999999/intents", headers=bearer(owner["token"])
        )
    ).status_code == 404
