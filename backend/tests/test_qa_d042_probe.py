"""QA gate probes for D-042 wave B (B6–B8) — independent acceptance
verification, complements tests/test_leads_pipeline_d042.py.

Covers: B8 DB persistence of the pool flip, 404, TM row-scoping (documented
actual behavior), B7 enrichment edge cases (latest-by-id across two records,
unknown stage_code, stages in BOTH funnels), LeadOut key surface (17 keys).
"""

import httpx
import pytest
from sqlalchemy import text

from app.models.crm import Lead, Team, TeamMembership, UserFunnelStageHistory
from app.models.identity import User, UserRole

from conftest import PROTECTED, bearer, make_user


async def _grant_role(session, user_id: int, code: str) -> None:
    role_id = (
        await session.execute(text("SELECT id FROM roles WHERE code = :c"), {"c": code})
    ).scalar_one()
    session.add(UserRole(user_id=user_id, role_id=role_id))
    await session.commit()


async def _person(session, email: str) -> User:
    person = User(email=email, locale="ru", status="active")
    session.add(person)
    await session.flush()
    await _grant_role(session, person.id, "partner")
    await session.commit()
    await session.refresh(person)
    return person


async def _stage(client, token: str, user_id: int, funnel: str, code: str) -> None:
    r = await client.post(
        f"/api/v1/users/{user_id}/funnel/{funnel}/stages",
        json={"stage_code": code},
        headers=bearer(token),
    )
    assert r.status_code == 201, r.text


# --- B8 ---------------------------------------------------------------------


async def test_b8_to_pool_acceptance(client: httpx.AsyncClient, session) -> None:
    """B8: personal→central persists in DB with cleared assignment;
    second call 422; central 422; unknown 404; partner 403."""
    owner = await make_user(client, "qa-b8-owner@example.com", role_codes=["owner"])
    partner = await make_user(client, "qa-b8-partner@example.com", role_codes=["partner"])
    lead = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": partner["id"]},
        headers=PROTECTED,
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]

    returned = await client.post(
        f"/api/v1/leads/{lead_id}/to-pool", headers=bearer(owner["token"])
    )
    assert returned.status_code == 200, returned.text

    # Persistence: read the row back through a fresh ORM query.
    session.expire_all()
    row = await session.get(Lead, lead_id)
    assert row.type == "central"
    assert row.assigned_user_id is None
    assert row.assigned_at is None

    # Second call on the now-central lead → 422.
    again = await client.post(
        f"/api/v1/leads/{lead_id}/to-pool", headers=bearer(owner["token"])
    )
    assert again.status_code == 422

    # A central lead cannot be "returned" → 422.
    central = await client.post(
        "/api/v1/leads", json={"type": "central"}, headers=PROTECTED
    )
    r = await client.post(
        f"/api/v1/leads/{central.json()['id']}/to-pool", headers=bearer(owner["token"])
    )
    assert r.status_code == 422

    # Unknown lead → 404.
    r = await client.post("/api/v1/leads/999999/to-pool", headers=bearer(owner["token"]))
    assert r.status_code == 404

    # Partner has no leads:assign → 403.
    r = await client.post(
        f"/api/v1/leads/{lead_id}/to-pool", headers=bearer(partner["token"])
    )
    assert r.status_code == 403


async def test_b8_tm_scope_actual(client: httpx.AsyncClient, session) -> None:
    """FIXED (review P2): to-pool now mirrors the assign restriction — a
    non-owner TM may return only leads assigned within his managed teams
    (or to himself); an outsider-assigned lead → 403."""
    tm = await make_user(client, "qa-b8tm-tm@example.com", role_codes=["team_manager"])
    member = await make_user(client, "qa-b8tm-member@example.com", role_codes=["partner"])
    outsider = await make_user(client, "qa-b8tm-out@example.com", role_codes=["partner"])

    session.add(Team(name="QA B8 TM team", owner_user_id=tm["id"]))
    await session.commit()
    team_id = (
        await session.execute(
            text("SELECT id FROM teams WHERE name = 'QA B8 TM team'")
        )
    ).scalar_one()
    session.add(
        TeamMembership(team_id=team_id, user_id=member["id"], team_role="member")
    )
    await session.commit()

    in_lead = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": member["id"]},
        headers=PROTECTED,
    )
    out_lead = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": outsider["id"]},
        headers=PROTECTED,
    )
    assert in_lead.status_code == 201 and out_lead.status_code == 201

    # GET /leads scope: TM sees his team's lead, not the outsider's.
    listed = await client.get("/api/v1/leads", headers=bearer(tm["token"]))
    ids = {r["id"] for r in listed.json()}
    assert in_lead.json()["id"] in ids
    assert out_lead.json()["id"] not in ids

    own = await client.post(
        f"/api/v1/leads/{in_lead.json()['id']}/to-pool", headers=bearer(tm["token"])
    )
    out = await client.post(
        f"/api/v1/leads/{out_lead.json()['id']}/to-pool", headers=bearer(tm["token"])
    )
    # Fixed behavior: in-scope → 200, out-of-scope → 403.
    assert own.status_code == 200, own.text
    assert out.status_code == 403


# --- B7 ---------------------------------------------------------------------


async def test_b7_latest_record_wins(client: httpx.AsyncClient, session) -> None:
    """Two customer-funnel records → the latest by id is shown."""
    owner = await make_user(client, "qa-b7-owner@example.com", role_codes=["owner"])
    person = await _person(session, "qa-b7-latest@example.com")
    lead = await client.post(
        "/api/v1/leads", json={"type": "central", "user_id": person.id}, headers=PROTECTED
    )
    assert lead.status_code == 201, lead.text
    await _stage(client, owner["token"], person.id, "customer", "visitor")
    await _stage(client, owner["token"], person.id, "customer", "subscriber")

    rows = (await client.get("/api/v1/leads", headers=bearer(owner["token"]))).json()
    row = next(r for r in rows if r["id"] == lead.json()["id"])
    assert row["stage_code"] == "subscriber"
    assert row["stage_name_ru"] == "Подписчик канала"


async def test_b7_unknown_stage_code(client: httpx.AsyncClient, session) -> None:
    """Stage code without a funnel_stages row (inserted directly, e.g. a
    D-074 removed stage) → shown as "stage not set" (D-072), not as a raw
    code: stage_code/stage_name_ru are None for the lead row."""
    owner = await make_user(client, "qa-b7u-owner@example.com", role_codes=["owner"])
    person = await _person(session, "qa-b7-unknown@example.com")
    lead = await client.post(
        "/api/v1/leads", json={"type": "central", "user_id": person.id}, headers=PROTECTED
    )
    session.add(
        UserFunnelStageHistory(
            user_id=person.id, funnel_type="customer", stage_code="ghost_stage"
        )
    )
    await session.commit()

    rows = (await client.get("/api/v1/leads", headers=bearer(owner["token"]))).json()
    row = next(r for r in rows if r["id"] == lead.json()["id"])
    assert row["stage_code"] is None
    assert row["stage_name_ru"] is None


async def test_b7_both_funnels_customer_counts(client: httpx.AsyncClient, session) -> None:
    """A user with stages in BOTH funnels: only the CUSTOMER funnel counts —
    the latest customer record must show even when a partner record was
    appended after it."""
    owner = await make_user(client, "qa-b7bf-owner@example.com", role_codes=["owner"])
    p_customer_first = await _person(session, "qa-b7-cf@example.com")
    p_partner_first = await _person(session, "qa-b7-pf@example.com")
    lead_cf = await client.post(
        "/api/v1/leads",
        json={"type": "central", "user_id": p_customer_first.id},
        headers=PROTECTED,
    )
    lead_pf = await client.post(
        "/api/v1/leads",
        json={"type": "central", "user_id": p_partner_first.id},
        headers=PROTECTED,
    )

    # Case A: customer record first, partner record appended later.
    await _stage(client, owner["token"], p_customer_first.id, "customer", "visitor")
    await _stage(client, owner["token"], p_customer_first.id, "partner", "income_interested")

    # Case B (control): partner record first, customer appended later.
    await _stage(client, owner["token"], p_partner_first.id, "partner", "income_interested")
    await _stage(client, owner["token"], p_partner_first.id, "customer", "subscriber")

    rows = (await client.get("/api/v1/leads", headers=bearer(owner["token"]))).json()
    by_id = {r["id"]: r for r in rows}
    # A: latest customer stage must still be shown (visitor).
    assert by_id[lead_cf.json()["id"]]["stage_code"] == "visitor"
    # B: latest customer stage shown (subscriber).
    assert by_id[lead_pf.json()["id"]]["stage_code"] == "subscriber"


async def test_b7_key_surface_13_keys(client: httpx.AsyncClient) -> None:
    """GET /leads rows carry exactly the LeadOut keys."""
    owner = await make_user(client, "qa-keys-owner@example.com", role_codes=["owner"])
    await client.post("/api/v1/leads", json={"type": "central"}, headers=PROTECTED)
    rows = (await client.get("/api/v1/leads", headers=bearer(owner["token"]))).json()
    assert rows
    expected = {
        "id", "type", "user_id", "assigned_user_id", "assigned_at",
        "created_by", "created_at", "updated_at",
        "user_name", "assigned_user_name", "assigned_user_teams",
        "stage_code", "stage_name_ru",
        "interests", "consultation_open",  # D-052
        "telegram_username", "email", "phone",  # D-057
    "source", "source_campaign", "qualified",
    "qualification_basis",
        "survey", "channel_subscribed",  # D-066 / D-068-D-069
        "user_locale", "user_country_name",  # D-075
}
    assert set(rows[0].keys()) == expected
    assert len(expected) == 26  # + interests, consultation_open (D-052), contacts (D-057), survey/channel_subscribed (D-066/D-069), language/country (D-075)
