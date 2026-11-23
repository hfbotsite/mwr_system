"""Consultation endpoint tests (MVP-003, ТЗ §4.7 п.3): append-only records,
default date, sorting, permission/scoping; naive-datetime UTC handling
(MVP-003a)."""

from datetime import datetime, timedelta, timezone

import httpx

from app.schemas.registration import ConsultationCreate

from conftest import PROTECTED, bearer, make_user


def test_consultation_date_naive_interpreted_as_utc() -> None:
    """Naive consultation_date → UTC; tz-aware value keeps its offset."""
    naive = ConsultationCreate(consultation_date="2026-01-15T10:00:00")
    assert naive.consultation_date == datetime(2026, 1, 15, 10, 0, tzinfo=timezone.utc)

    aware = ConsultationCreate(consultation_date="2026-01-15T10:00:00+03:00")
    assert aware.consultation_date.utcoffset() == timedelta(hours=3)

    assert ConsultationCreate().consultation_date is None


async def create_consultation(client, token, user_id, payload=None):
    return await client.post(
        f"/api/v1/users/{user_id}/consultations",
        json=payload or {},
        headers=bearer(token),
    )


async def list_consultations(client, token, user_id):
    return await client.get(
        f"/api/v1/users/{user_id}/consultations", headers=bearer(token)
    )


async def test_consultation_create_default_date_and_fields(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-cons@example.com", role_codes=["owner"])
    target = await make_user(client, "target-cons@example.com")

    response = await create_consultation(
        client, owner["token"], target["id"], {"summary": "asked about membership"}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["user_id"] == target["id"]
    assert body["summary"] == "asked about membership"
    assert body["consultation_date"] == body["created_at"]  # default
    assert body["created_by"] == owner["id"]
    assert body["note"] is None


async def test_consultation_explicit_date_list_sorted(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-sort@example.com", role_codes=["owner"])
    target = await make_user(client, "target-sort@example.com")

    dates = [
        "2026-11-10T15:00:00Z",
        "2026-11-01T12:00:00Z",
        None,  # default (creation time, the latest)
    ]
    expected: list[str] = []
    for consultation_date in dates:
        payload = {"consultation_date": consultation_date} if consultation_date else {}
        response = await create_consultation(
            client, owner["token"], target["id"], payload
        )
        assert response.status_code == 201, response.text
        expected.append(
            response.json()["consultation_date"] or response.json()["created_at"]
        )

    listed = await list_consultations(client, owner["token"], target["id"])
    assert listed.status_code == 200
    body = listed.json()
    effective = [
        item["consultation_date"] or item["created_at"] for item in body
    ]
    assert effective == sorted(expected)


async def test_consultation_foreign_user_403(client: httpx.AsyncClient) -> None:
    partner = await make_user(client, "p-cons@example.com", role_codes=["partner"])
    lead_user = await make_user(client, "lead-cons@example.com")
    stranger = await make_user(client, "stranger-cons@example.com")
    assert (
        await client.post(
            "/api/v1/leads",
            json={
                "type": "personal",
                "user_id": lead_user["id"],
                "assigned_user_id": partner["id"],
            },
            headers=PROTECTED,
        )
    ).status_code == 201

    allowed = await create_consultation(
        client,
        partner["token"],
        lead_user["id"],
        {"summary": "talked after the trip"},
    )
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["created_by"] == partner["id"]

    listing = await list_consultations(client, partner["token"], lead_user["id"])
    assert listing.status_code == 200
    assert len(listing.json()) == 1

    denied = await create_consultation(client, partner["token"], stranger["id"], {})
    assert denied.status_code == 403


async def test_consultation_requires_permissions(client: httpx.AsyncClient) -> None:
    viewer = await make_user(client, "viewer-cons@example.com", role_codes=["viewer"])
    target = await make_user(client, "target-cons2@example.com")

    denied_write = await create_consultation(client, viewer["token"], target["id"], {})
    assert denied_write.status_code == 403
    assert denied_write.json()["detail"] == "Permission required: funnel:write"

    denied_read = await list_consultations(client, viewer["token"], target["id"])
    assert denied_read.status_code == 403
    assert denied_read.json()["detail"] == "Permission required: funnel:read"


async def test_consultations_append_only_no_put_delete(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-app2@example.com", role_codes=["owner"])
    target = await make_user(client, "target-app2@example.com")
    assert (
        await create_consultation(client, owner["token"], target["id"], {})
    ).status_code == 201

    put = await client.put(
        f"/api/v1/users/{target['id']}/consultations",
        json={"summary": "edited"},
        headers=bearer(owner["token"]),
    )
    assert put.status_code == 405
    delete = await client.delete(
        f"/api/v1/users/{target['id']}/consultations",
        headers=bearer(owner["token"]),
    )
    assert delete.status_code == 405


async def test_consultation_unknown_user_404(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-404c@example.com", role_codes=["owner"])
    assert (
        await create_consultation(client, owner["token"], 999999, {})
    ).status_code == 404
    assert (
        await list_consultations(client, owner["token"], 999999)
    ).status_code == 404
