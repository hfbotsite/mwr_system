"""D-038 dashboard package tests: period selector on /admin/stats,
bot returns tile, consultations states, central-pool auto-reminder
(second application of the D-037 mechanism), verification_status filter
on the users list."""

from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select

from app.models.content import SchedulerTask
from app.models.marketing import ShareLink, TouchEvent
from app.models.registration import RegistrationVerification

from conftest import PROTECTED, bearer, make_user


async def _mk_link(client, token, code):
    resp = await client.post(
        "/api/v1/links",
        json={"source": "instagram", "referrer_type": "system"},
        headers=bearer(token),
    )
    assert resp.status_code == 201, resp.json()
    return resp.json()


async def test_stats_period_and_new_counters(client: httpx.AsyncClient, session) -> None:
    """period=0/7/30: users_new, consultations_new, bot_returns, and the
    consultations_pending state; invalid period → 422; old field name
    users_new_7d is gone."""
    owner = await make_user(client, "owner-d38@example.com", role_codes=["owner"])

    # a touch through a share link NOW
    link = ShareLink(code="d38touchabc", source="instagram",
                     referrer_type="system", is_active=True)
    session.add(link)
    await session.flush()
    session.add(TouchEvent(share_link_id=link.id, telegram_user_id=42,
                           raw_payload="s", created_at=datetime.now(timezone.utc)))
    # an OLD touch (40 days) — outside 7/30 windows
    session.add(TouchEvent(share_link_id=link.id, telegram_user_id=43,
                           raw_payload="s",
                           created_at=datetime.now(timezone.utc) - timedelta(days=40)))
    await session.commit()

    r7 = await client.get("/api/v1/admin/stats?period=7", headers=bearer(owner["token"]))
    assert r7.status_code == 200
    d7 = r7.json()
    assert d7["period_days"] == 7
    assert "users_new_7d" not in d7 and "users_new" in d7
    assert d7["bot_returns"] == 1

    r0 = await client.get("/api/v1/admin/stats?period=0", headers=bearer(owner["token"]))
    assert r0.json()["bot_returns"] == 2
    assert r0.json()["period_days"] == 0

    r30 = await client.get("/api/v1/admin/stats?period=30", headers=bearer(owner["token"]))
    assert r30.json()["period_days"] == 30

    bad = await client.get("/api/v1/admin/stats?period=14", headers=bearer(owner["token"]))
    assert bad.status_code == 422


async def test_stats_consultations_pending(client: httpx.AsyncClient, session) -> None:
    """consultations_new counts consultations in the period;
    consultations_pending counts users whose LATEST verification status is
    awaiting_confirmation (older records do not count)."""
    owner = await make_user(client, "owner-d38c@example.com", role_codes=["owner"])
    p1 = await make_user(client, "p-d38a@example.com", role_codes=["partner"])
    p2 = await make_user(client, "p-d38b@example.com", role_codes=["partner"])

    await client.post(
        f"/api/v1/users/{p1['id']}/consultations",
        json={"summary": "d38"},
        headers=bearer(owner["token"]),
    )
    # p1: old status → awaiting_confirmation (latest)
    session.add_all([
        RegistrationVerification(user_id=p1["id"], status="link_sent"),
        RegistrationVerification(user_id=p1["id"], status="awaiting_confirmation"),
    ])
    # p2: awaiting once, then confirmed → NOT pending
    session.add_all([
        RegistrationVerification(user_id=p2["id"], status="awaiting_confirmation"),
        RegistrationVerification(user_id=p2["id"], status="registration_confirmed"),
    ])
    await session.commit()

    resp = await client.get("/api/v1/admin/stats?period=0", headers=bearer(owner["token"]))
    assert resp.status_code == 200
    data = resp.json()
    assert data["consultations_total"] >= 1 and data["consultations_new"] >= 1
    assert data["consultations_pending"] == 1  # only p1


async def test_central_pool_reminder_once(client: httpx.AsyncClient, session) -> None:
    """Central pool > 0 → an owner-role organizer task for today (D-038,
    second application of D-037); a second fetch does not duplicate."""
    owner = await make_user(client, "owner-d38r@example.com", role_codes=["owner"])
    await client.post("/api/v1/leads", json={"type": "central"}, headers=PROTECTED)

    first = await client.get("/api/v1/admin/stats?period=7", headers=bearer(owner["token"]))
    assert first.status_code == 200
    assert first.json()["leads_central_unassigned"] >= 1

    tasks = (await session.execute(select(SchedulerTask))).scalars().all()
    reminders = [t for t in tasks if "auto-rule:central-pool" in (t.note or "")]
    assert len(reminders) == 1
    task = reminders[0]
    assert task.assignee_role_code == "owner"
    assert "Нераспределённых central-лидов" in task.title
    assert task.created_by == owner["id"]

    second = await client.get("/api/v1/admin/stats?period=7", headers=bearer(owner["token"]))
    assert second.status_code == 200
    tasks2 = (await session.execute(select(SchedulerTask))).scalars().all()
    assert len([t for t in tasks2 if "auto-rule:central-pool" in (t.note or "")]) == 1


async def test_central_pool_no_reminder_when_empty(client: httpx.AsyncClient, session) -> None:
    owner = await make_user(client, "owner-d38n@example.com", role_codes=["owner"])
    resp = await client.get("/api/v1/admin/stats?period=7", headers=bearer(owner["token"]))
    assert resp.status_code == 200
    tasks = (await session.execute(select(SchedulerTask))).scalars().all()
    assert all("auto-rule:central-pool" not in (t.note or "") for t in tasks)


async def test_users_verification_status_filter(client: httpx.AsyncClient, session) -> None:
    """GET /users?verification_status=... filters by the LATEST
    verification record; unknown status → 422."""
    owner = await make_user(client, "owner-d38u@example.com", role_codes=["owner"])
    p1 = await make_user(client, "p-d38u1@example.com", role_codes=["partner"])
    p2 = await make_user(client, "p-d38u2@example.com", role_codes=["partner"])
    session.add_all([
        RegistrationVerification(user_id=p1["id"], status="awaiting_confirmation"),
        RegistrationVerification(user_id=p2["id"], status="registration_confirmed"),
    ])
    await session.commit()

    ok = await client.get(
        "/api/v1/users?verification_status=awaiting_confirmation",
        headers=bearer(owner["token"]),
    )
    assert ok.status_code == 200
    emails = [u["email"] for u in ok.json()["items"]]
    assert "p-d38u1@example.com" in emails
    assert "p-d38u2@example.com" not in emails

    bad = await client.get(
        "/api/v1/users?verification_status=hacker_status",
        headers=bearer(owner["token"]),
    )
    assert bad.status_code == 422
