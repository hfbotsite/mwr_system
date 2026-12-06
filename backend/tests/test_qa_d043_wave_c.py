"""QA gate D-043 wave C — acceptance probes (a)-(d).

Read-only versus product code; written by qa-engineer to verify:
(a) multiple intents for one person → qualified once, basis names one
    (determinism check);
(b) latest touch wins (telegram/campaign-X then instagram/campaign-Y
    → instagram/campaign-Y);
(c) latest touch with campaign NULL → source shown, campaign None;
(d) qualified/touched person whose lead has user_id NULL → lead not
    qualified, source None; no cross-contamination between persons.
"""

import httpx
from sqlalchemy import text

from app.models.audience import UserIntent
from app.models.identity import User, UserRole
from app.models.marketing import TouchEvent

from conftest import PROTECTED, bearer, make_user


async def _grant(session, user_id: int, code: str) -> None:
    role_id = (
        await session.execute(text("SELECT id FROM roles WHERE code = :c"), {"c": code})
    ).scalar_one()
    session.add(UserRole(user_id=user_id, role_id=role_id))
    await session.commit()


async def _intent_id(session, code: str) -> int:
    return (
        await session.execute(text("SELECT id FROM intents WHERE code = :c"), {"c": code})
    ).scalar_one()


async def _mk_person(session, email: str) -> User:
    person = User(email=email, locale="ru", status="active")
    session.add(person)
    await session.flush()
    await _grant(session, person.id, "partner")
    return person


async def test_a_multiple_intents_qualified_once(
    client: httpx.AsyncClient, session
) -> None:
    owner = await make_user(client, "owner-qa-a@example.com", role_codes=["owner"])
    person = await _mk_person(session, "qa-a@example.com")
    session.add(UserIntent(user_id=person.id, intent_id=await _intent_id(session, "travel_user"), source="bot"))
    session.add(UserIntent(user_id=person.id, intent_id=await _intent_id(session, "club_membership"), source="bot"))
    await session.commit()
    lead = await client.post(
        "/api/v1/leads", json={"type": "central", "user_id": person.id},
        headers=PROTECTED,
    )
    assert lead.status_code == 201, lead.text
    listed = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    rows = {r["id"]: r for r in listed.json()}
    row = rows[lead.json()["id"]]
    assert row["qualified"] is True
    assert row["qualification_basis"] is not None
    assert row["qualification_basis"].startswith("интент: ")
    # Basis names exactly ONE intent, and it is one of the two seeded names.
    basis_name = row["qualification_basis"].removeprefix("интент: ")
    assert basis_name in {"Путешествия", "Членство клуба"}, basis_name
    # Determinism probe: repeat the endpoint's exact query 5 times and
    # check whether the row order (and thus the dict winner) is stable
    # without ORDER BY.
    q = (
        "SELECT ui.user_id, i.name_ru, i.code FROM user_intents ui "
        "JOIN intents i ON i.id = ui.intent_id WHERE ui.user_id = :uid"
    )
    outcomes = set()
    for _ in range(5):
        r = (await session.execute(text(q), {"uid": person.id})).all()
        outcomes.add((r[-1][1] or r[-1][2]) if r else None)
    print(f"[qa-d043-a] basis winners over 5 raw repeats: {sorted(outcomes)}")


async def test_b_latest_touch_wins(client: httpx.AsyncClient, session) -> None:
    owner = await make_user(client, "owner-qa-b@example.com", role_codes=["owner"])
    person = await _mk_person(session, "qa-b@example.com")
    session.add(TouchEvent(user_id=person.id, raw_payload="t1",
                           source="telegram", campaign="campaign-X"))
    session.add(TouchEvent(user_id=person.id, raw_payload="t2",
                           source="instagram", campaign="campaign-Y"))
    await session.commit()
    lead = await client.post(
        "/api/v1/leads", json={"type": "central", "user_id": person.id},
        headers=PROTECTED,
    )
    assert lead.status_code == 201, lead.text
    listed = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    rows = {r["id"]: r for r in listed.json()}
    row = rows[lead.json()["id"]]
    assert row["source"] == "instagram", row
    assert row["source_campaign"] == "campaign-Y", row


async def test_c_latest_touch_null_campaign(client: httpx.AsyncClient, session) -> None:
    owner = await make_user(client, "owner-qa-c@example.com", role_codes=["owner"])
    person = await _mk_person(session, "qa-c@example.com")
    # Older touch HAS a campaign; latest has none — the pair must come
    # from the single latest row (source yes, campaign None), not mixed.
    session.add(TouchEvent(user_id=person.id, raw_payload="old",
                           source="telegram", campaign="campaign-OLD"))
    session.add(TouchEvent(user_id=person.id, raw_payload="new",
                           source="instagram", campaign=None))
    await session.commit()
    lead = await client.post(
        "/api/v1/leads", json={"type": "central", "user_id": person.id},
        headers=PROTECTED,
    )
    assert lead.status_code == 201, lead.text
    listed = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    rows = {r["id"]: r for r in listed.json()}
    row = rows[lead.json()["id"]]
    assert row["source"] == "instagram", row
    assert row["source_campaign"] is None, row


async def test_d_lead_without_user_not_qualified(client: httpx.AsyncClient, session) -> None:
    owner = await make_user(client, "owner-qa-d@example.com", role_codes=["owner"])
    # A fully qualified+touched person whose touch/intents exist in DB,
    # but the lead below has user_id NULL (manual central lead).
    person = await _mk_person(session, "qa-d-person@example.com")
    session.add(TouchEvent(user_id=person.id, raw_payload="t",
                           source="instagram", campaign="camp-d"))
    session.add(UserIntent(user_id=person.id, intent_id=await _intent_id(session, "travel_user"), source="bot"))
    await session.commit()
    lead = await client.post(
        "/api/v1/leads", json={"type": "central", "created_by": owner["id"]},
        headers=PROTECTED,
    )
    assert lead.status_code == 201, lead.text
    listed = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    rows = {r["id"]: r for r in listed.json()}
    row = rows[lead.json()["id"]]
    assert row["user_id"] is None
    assert row["qualified"] is False, row
    assert row["qualification_basis"] is None, row
    assert row["source"] is None, row
    assert row["source_campaign"] is None, row
