"""D-042 wave B tests: B7 funnel stage in the leads list (enrichment),
B8 return-to-pool endpoint."""

import httpx

from sqlalchemy import select

from app.models.crm import Lead
from app.models.identity import User, UserRole

from conftest import PROTECTED, bearer, make_user


async def _grant_role(session, user_id: int, code: str) -> None:
    role_id = (
        await session.execute(text("SELECT id FROM roles WHERE code = :c"), {"c": code})
    ).scalar_one()
    session.add(UserRole(user_id=user_id, role_id=role_id))
    await session.commit()


from sqlalchemy import text


async def test_leads_stage_enrichment(client: httpx.AsyncClient, session) -> None:
    """A lead's person with customer-funnel history → stage_code /
    stage_name_ru in the list; a lead without a user → None."""
    owner = await make_user(client, "owner-stg@example.com", role_codes=["owner"])
    person = User(email="stage-person@example.com", locale="ru", status="active")
    session.add(person)
    await session.flush()
    await _grant_role(session, person.id, "partner")
    await session.commit()
    await session.refresh(person)

    lead = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": person.id, "user_id": person.id},
        headers=PROTECTED,
    )
    # LeadCreate may not accept user_id — if rejected, create central and
    # assign is not needed; just verify through the service surface.
    if lead.status_code == 422:
        lead = await client.post("/api/v1/leads", json={"type": "central"}, headers=PROTECTED)
        assert lead.status_code == 201
        from app.models.crm import Lead as LeadModel

        row = await session.get(LeadModel, lead.json()["id"])
        row.user_id = person.id
        await session.commit()

    # append a customer-funnel stage for the person
    stage = await client.post(
        f"/api/v1/users/{person.id}/funnel/customer/stages",
        json={"stage_code": "visitor"},  # seeded customer funnel stage
        headers=bearer(owner["token"]),
    )
    assert stage.status_code == 201, stage.text

    listed = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    assert listed.status_code == 200
    row = next(r for r in listed.json() if r["id"] == lead.json()["id"])
    assert row["stage_code"] == "visitor"
    assert row["stage_name_ru"]  # resolved from funnel_stages

    # a lead without a linked user → no stage
    plain = await client.post("/api/v1/leads", json={"type": "central"}, headers=PROTECTED)
    listed2 = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    row2 = next(r for r in listed2.json() if r["id"] == plain.json()["id"])
    assert row2["stage_code"] is None and row2["stage_name_ru"] is None


async def test_return_lead_to_pool(client: httpx.AsyncClient) -> None:
    """B8: personal → central, assignment cleared; central lead → 422;
    partner without leads:assign → 403."""
    owner = await make_user(client, "owner-tp@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-tp@example.com", role_codes=["partner"])
    lead = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": partner["id"]},
        headers=PROTECTED,
    )
    assert lead.status_code == 201
    lead_id = lead.json()["id"]

    returned = await client.post(
        f"/api/v1/leads/{lead_id}/to-pool", headers=bearer(owner["token"])
    )
    assert returned.status_code == 200
    body = returned.json()
    assert body["type"] == "central"
    assert body["assigned_user_id"] is None
    assert body["assigned_at"] is None

    # returning again → 422 (it is already central)
    again = await client.post(
        f"/api/v1/leads/{lead_id}/to-pool", headers=bearer(owner["token"])
    )
    assert again.status_code == 422

    # a central lead cannot be "returned"
    central = await client.post("/api/v1/leads", json={"type": "central"}, headers=PROTECTED)
    bad = await client.post(
        f"/api/v1/leads/{central.json()['id']}/to-pool", headers=bearer(owner["token"])
    )
    assert bad.status_code == 422

    # partner has no leads:assign → 403
    denied = await client.post(
        f"/api/v1/leads/{lead_id}/to-pool", headers=bearer(partner["token"])
    )
    assert denied.status_code == 403
