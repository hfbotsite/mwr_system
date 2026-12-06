"""D-043 wave C tests: source attribution (latest touch) and the interim
qualification badge (any fixed intent — D-036 interim criterion) on the
leads list."""

import httpx
from sqlalchemy import text

from app.models.identity import User, UserRole
from app.models.marketing import ShareLink, TouchEvent

from conftest import PROTECTED, bearer, make_user


async def test_leads_source_and_qualification(
    client: httpx.AsyncClient, session
) -> None:
    owner = await make_user(client, "owner-src@example.com", role_codes=["owner"])

    # Person A: touch via an instagram campaign + intent → campaign source,
    # qualified.
    person_a = User(email="src-a@example.com", locale="ru", status="active")
    session.add(person_a)
    await session.flush()
    await _grant(session, person_a.id, "partner")
    link = ShareLink(code="srcabc1234", source="instagram",
                     campaign="ig_reels_001", referrer_type="system",
                     is_active=True)
    session.add(link)
    await session.flush()
    session.add(TouchEvent(share_link_id=link.id, user_id=person_a.id,
                           raw_payload="s", source="instagram",
                           campaign="ig_reels_001"))
    intent_id = (
        await session.execute(text("SELECT id FROM intents WHERE code = 'travel_user'"))
    ).scalar_one()
    from app.models.audience import UserIntent

    session.add(UserIntent(user_id=person_a.id, intent_id=intent_id, source="bot"))
    await session.commit()

    lead_a = await client.post(
        "/api/v1/leads",
        json={"type": "central", "user_id": person_a.id},
        headers=PROTECTED,
    )
    assert lead_a.status_code == 201, lead_a.text

    # Person B: no touches, no intents → manual, not qualified.
    person_b = User(email="src-b@example.com", locale="ru", status="active")
    session.add(person_b)
    await session.flush()
    await _grant(session, person_b.id, "partner")
    await session.commit()
    lead_b = await client.post(
        "/api/v1/leads",
        json={"type": "central", "user_id": person_b.id},
        headers=PROTECTED,
    )
    assert lead_b.status_code == 201

    listed = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    assert listed.status_code == 200
    rows = {r["id"]: r for r in listed.json()}
    ra = rows[lead_a.json()["id"]]
    assert ra["source"] == "instagram"
    assert ra["source_campaign"] == "ig_reels_001"
    assert ra["qualified"] is True
    assert "интент" in (ra["qualification_basis"] or "")
    rb = rows[lead_b.json()["id"]]
    assert rb["source"] is None and rb["source_campaign"] is None
    assert rb["qualified"] is False and rb["qualification_basis"] is None


async def _grant(session, user_id: int, code: str) -> None:
    role_id = (
        await session.execute(text("SELECT id FROM roles WHERE code = :c"), {"c": code})
    ).scalar_one()
    session.add(UserRole(user_id=user_id, role_id=role_id))
    await session.commit()
