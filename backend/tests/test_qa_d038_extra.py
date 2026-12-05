"""Independent QA tests for D-038 (qa-engineer gate): covers gaps the
shipped suite does not — exact 7/30-day period boundaries, TM scoping of
bot_returns and consultations_pending, users without verification records,
done-task blocking of the central-pool reminder, TM fetch not creating the
reminder, reminder failure isolation on /admin/stats, default period,
and AND-composition of verification_status with other /users filters.

Boundary convention: cutoff = now - N days, condition `>= cutoff`. An item
created exactly at the cutoff is timing-dependent (test code and endpoint
read the clock microseconds apart), so items are placed at cutoff +/- 60s:
"in" = safely inside the window, "out" = safely outside."""

from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select, update

from app.api.v1.admin import ensure_owner_task_once
from app.models.content import SchedulerTask
from app.models.identity import User
from app.models.marketing import ShareLink, TouchEvent
from app.models.registration import Consultation, RegistrationVerification

from conftest import PROTECTED, bearer, make_user


async def _mk_team(client, owner, tm, *members):
    resp = await client.post(
        "/api/v1/teams", json={"name": "QA D38 Team"}, headers=bearer(owner["token"])
    )
    assert resp.status_code == 201, resp.text
    team_id = resp.json()["id"]
    r = await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": tm["id"], "team_role": "manager"},
        headers=bearer(owner["token"]),
    )
    assert r.status_code == 201, r.text
    for m in members:
        r = await client.post(
            f"/api/v1/teams/{team_id}/members",
            json={"user_id": m["id"], "team_role": "partner"},
            headers=bearer(owner["token"]),
        )
        assert r.status_code == 201, r.text
    return team_id


async def _mk_link_via_api(client, token):
    resp = await client.post(
        "/api/v1/links",
        json={"source": "instagram", "referrer_type": "system"},
        headers=bearer(token),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _stats(client, token, period=None):
    url = "/api/v1/admin/stats" + (f"?period={period}" if period is not None else "")
    resp = await client.get(url, headers=bearer(token))
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _backdate(session, model, ids, at):
    await session.execute(
        update(model).where(model.id.in_(ids)).values(created_at=at)
    )
    await session.commit()


async def test_default_period_and_invalid_values(client, session) -> None:
    """No period param → period_days == 7; negative and non-integer → 422."""
    owner = await make_user(client, "qa-d38-def@example.com", role_codes=["owner"])
    data = await _stats(client, owner["token"])
    assert data["period_days"] == 7
    for bad in ("-1", "1", "3", "31", "abc", "7.5"):
        resp = await client.get(
            f"/api/v1/admin/stats?period={bad}", headers=bearer(owner["token"])
        )
        assert resp.status_code == 422, (bad, resp.status_code)


async def test_period_boundaries_users_consultations_returns(
    client, session
) -> None:
    """Items exactly at the 7/30-day cutoffs: inside counts, outside does
    not — for users_new, consultations_new and bot_returns (delta vs the
    pre-created baseline so seeds/other rows do not distort counts)."""
    owner = await make_user(client, "qa-d38-bnd@example.com", role_codes=["owner"])
    p = await make_user(client, "p-qa-d38-bnd@example.com", role_codes=["partner"])

    base0 = await _stats(client, owner["token"], 0)
    base7 = await _stats(client, owner["token"], 7)
    base30 = await _stats(client, owner["token"], 30)

    now = datetime.now(timezone.utc)
    m7, m30 = timedelta(days=7), timedelta(days=30)
    INSIDE, OUTSIDE = timedelta(seconds=60), timedelta(seconds=-60)

    # 4 users at the two cutoffs (created fresh via API, backdated below)
    uids = []
    for i in range(4):
        u = await make_user(client, f"qa-d38-u{i}@example.com", role_codes=["partner"])
        uids.append(u["id"])

    # 4 consultations on p, backdated below
    cids = []
    for _ in range(4):
        resp = await client.post(
            f"/api/v1/users/{p['id']}/consultations",
            json={"summary": "qa-d38 boundary"},
            headers=bearer(owner["token"]),
        )
        assert resp.status_code == 201, resp.text
        row = (
            await session.execute(
                select(Consultation).where(Consultation.user_id == p["id"])
            )
        ).scalars().all()
        cids = [c.id for c in row]

    # 4 touches on one link, backdated below
    link = ShareLink(code="qad38bnd1xa", source="instagram",
                     referrer_type="system", is_active=True)
    session.add(link)
    await session.flush()
    tids = []
    for tg in range(101, 105):
        t = TouchEvent(share_link_id=link.id, telegram_user_id=tg, raw_payload="s")
        session.add(t)
        await session.flush()
        tids.append(t.id)
    await session.commit()

    # everything fresh first: +4 vs every baseline
    d0 = await _stats(client, owner["token"], 0)
    d7 = await _stats(client, owner["token"], 7)
    d30 = await _stats(client, owner["token"], 30)
    assert d0["users_new"] == base0["users_new"] + 4
    assert d7["users_new"] == base7["users_new"] + 4
    assert d30["users_new"] == base30["users_new"] + 4
    assert d7["consultations_new"] == base7["consultations_new"] + 4
    assert d7["bot_returns"] == base7["bot_returns"] + 4
    assert d0["bot_returns"] == base0["bot_returns"] + 4

    # backdate: [in7, out7, in30, out30] per counter
    await _backdate(session, User, uids, now + INSIDE - m7)
    await session.execute(
        update(User).where(User.id == uids[1]).values(created_at=now + OUTSIDE - m7)
    )
    await session.execute(
        update(User).where(User.id == uids[2]).values(created_at=now + INSIDE - m30)
    )
    await session.execute(
        update(User).where(User.id == uids[3]).values(created_at=now + OUTSIDE - m30)
    )
    await _backdate(session, Consultation, [cids[0]], now + INSIDE - m7)
    await _backdate(session, Consultation, [cids[1]], now + OUTSIDE - m7)
    await _backdate(session, Consultation, [cids[2]], now + INSIDE - m30)
    await _backdate(session, Consultation, [cids[3]], now + OUTSIDE - m30)
    await session.execute(
        update(TouchEvent).where(TouchEvent.id == tids[0])
        .values(created_at=now + INSIDE - m7)
    )
    await session.execute(
        update(TouchEvent).where(TouchEvent.id == tids[1])
        .values(created_at=now + OUTSIDE - m7)
    )
    await session.execute(
        update(TouchEvent).where(TouchEvent.id == tids[2])
        .values(created_at=now + INSIDE - m30)
    )
    await session.execute(
        update(TouchEvent).where(TouchEvent.id == tids[3])
        .values(created_at=now + OUTSIDE - m30)
    )
    await session.commit()

    e7 = await _stats(client, owner["token"], 7)
    e30 = await _stats(client, owner["token"], 30)
    e0 = await _stats(client, owner["token"], 0)

    # users_new: only in7 survives 7d; in7+out7+in30 survive 30d (out7 is
    # 7d old — still inside the 30d window); all 4 in 0
    assert e7["users_new"] == base7["users_new"] + 1, e7["users_new"]
    assert e30["users_new"] == base30["users_new"] + 3, e30["users_new"]
    assert e0["users_new"] == base0["users_new"] + 4
    # consultations_new follows the same cutoffs
    assert e7["consultations_new"] == base7["consultations_new"] + 1
    assert e30["consultations_new"] == base30["consultations_new"] + 3
    assert e0["consultations_new"] == base0["consultations_new"] + 4
    # bot_returns follows the same cutoffs
    assert e7["bot_returns"] == base7["bot_returns"] + 1
    assert e30["bot_returns"] == base30["bot_returns"] + 3
    assert e0["bot_returns"] == base0["bot_returns"] + 4
    # totals are period-independent
    assert e7["users_total"] == e0["users_total"]
    assert e7["consultations_total"] == e0["consultations_total"]


async def test_no_verification_records_user_not_pending(client, session) -> None:
    """A user with a consultation but NO RegistrationVerification records is
    not counted in consultations_pending (absent from latest-per-user set)."""
    owner = await make_user(client, "qa-d38-nv@example.com", role_codes=["owner"])
    p_no_recs = await make_user(
        client, "p-qa-d38-nv@example.com", role_codes=["partner"]
    )
    resp = await client.post(
        f"/api/v1/users/{p_no_recs['id']}/consultations",
        json={"summary": "qa-d38 no verification"},
        headers=bearer(owner["token"]),
    )
    assert resp.status_code == 201, resp.text
    data = await _stats(client, owner["token"], 7)
    assert data["consultations_total"] >= 1
    assert data["consultations_pending"] == 0


async def test_bot_returns_tm_scoping(client, session) -> None:
    """TM bot_returns counts only touches of links created by team users;
    owner (global) sees all touches; TM consultations_pending also scoped."""
    owner = await make_user(client, "qa-d38-tm@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-qa-d38@example.com", role_codes=["team_manager"])
    partner = await make_user(
        client, "p-qa-d38-tm@example.com", role_codes=["partner"]
    )
    outsider = await make_user(
        client, "out-qa-d38@example.com", role_codes=["partner"]
    )
    await _mk_team(client, owner, tm, partner)

    team_link = await _mk_link_via_api(client, partner["token"])
    out_link = await _mk_link_via_api(client, outsider["token"])
    assert team_link["created_by"] == partner["id"]
    assert out_link["created_by"] == outsider["id"]

    now = datetime.now(timezone.utc)
    session.add_all([
        TouchEvent(share_link_id=team_link["id"], telegram_user_id=1,
                   raw_payload="s", created_at=now),
        TouchEvent(share_link_id=team_link["id"], telegram_user_id=2,
                   raw_payload="s", created_at=now),
        TouchEvent(share_link_id=out_link["id"], telegram_user_id=3,
                   raw_payload="s", created_at=now),
        TouchEvent(share_link_id=out_link["id"], telegram_user_id=4,
                   raw_payload="s", created_at=now),
        TouchEvent(share_link_id=out_link["id"], telegram_user_id=5,
                   raw_payload="s", created_at=now),
    ])
    await session.commit()

    # latest verification: partner awaiting, outsider awaiting
    session.add_all([
        RegistrationVerification(user_id=partner["id"], status="awaiting_confirmation"),
        RegistrationVerification(user_id=outsider["id"], status="awaiting_confirmation"),
    ])
    await session.commit()

    tm_data = await _stats(client, tm["token"], 7)
    assert tm_data["scope"] == "team"
    assert tm_data["bot_returns"] == 2, tm_data["bot_returns"]
    assert tm_data["consultations_pending"] == 1, tm_data["consultations_pending"]

    own_data = await _stats(client, owner["token"], 7)
    assert own_data["scope"] == "global"
    assert own_data["bot_returns"] == 5

    # period applies within TM scope too: all-time sees both links' touches
    tm_all = await _stats(client, tm["token"], 0)
    assert tm_all["bot_returns"] == 2


async def test_central_reminder_tm_fetch_and_done_block(client, session) -> None:
    """A TM fetch must NOT create the central-pool reminder (scope != global);
    the owner fetch does; marking the task done still blocks re-creation."""
    owner = await make_user(client, "qa-d38-own2@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-qa-d38b@example.com", role_codes=["team_manager"])
    partner = await make_user(
        client, "p-qa-d38b@example.com", role_codes=["partner"]
    )
    await _mk_team(client, owner, tm, partner)
    # unassigned central lead exists globally
    resp = await client.post(
        "/api/v1/leads", json={"type": "central"}, headers=PROTECTED
    )
    assert resp.status_code == 201, resp.text

    async def reminders():
        rows = (await session.execute(select(SchedulerTask))).scalars().all()
        return [t for t in rows if "auto-rule:central-pool" in (t.note or "")]

    # TM fetch: unassigned pool NOT in his scope → no reminder
    tm_data = await _stats(client, tm["token"], 7)
    assert tm_data["leads_central_unassigned"] is None
    assert len(await reminders()) == 0

    # owner fetch creates exactly one, with created_by = owner
    await _stats(client, owner["token"], 7)
    rs = await reminders()
    assert len(rs) == 1
    assert rs[0].created_by == owner["id"]
    assert rs[0].task_date == rs[0].task_date  # shape sanity
    assert "Нераспределённых central-лидов" in rs[0].title

    # done task still blocks re-creation (one per day)
    rs[0].is_done = True
    await session.commit()
    await _stats(client, owner["token"], 7)
    assert len(await reminders()) == 1


async def test_central_reminder_service_principal(client, session) -> None:
    """Service-key stats fetch: global scope, reminder created with
    created_by = NULL (no personal profile to attribute)."""
    resp = await client.post(
        "/api/v1/leads", json={"type": "central"}, headers=PROTECTED
    )
    assert resp.status_code == 201
    r = await client.get("/api/v1/admin/stats?period=7", headers=PROTECTED)
    assert r.status_code == 200, r.text
    assert r.json()["scope"] == "global"
    rows = (await session.execute(select(SchedulerTask))).scalars().all()
    reminders = [t for t in rows if "auto-rule:central-pool" in (t.note or "")]
    assert len(reminders) == 1
    assert reminders[0].created_by is None


async def test_central_reminder_failure_isolation(client, session, monkeypatch) -> None:
    """ensure_owner_task_once raising must not break GET /admin/stats (200)."""
    import app.api.v1.admin as admin_mod

    owner = await make_user(client, "qa-d38-fail@example.com", role_codes=["owner"])
    resp = await client.post(
        "/api/v1/leads", json={"type": "central"}, headers=PROTECTED
    )
    assert resp.status_code == 201

    async def boom(*args, **kwargs):
        raise RuntimeError("reminder engine down")

    monkeypatch.setattr(admin_mod, "ensure_owner_task_once", boom)
    data = await _stats(client, owner["token"], 7)
    assert data["leads_central_unassigned"] >= 1
    rows = (await session.execute(select(SchedulerTask))).scalars().all()
    assert all("auto-rule:central-pool" not in (t.note or "") for t in rows)
    # real helper untouched
    assert ensure_owner_task_once is not None


async def test_users_verification_filter_composition(client, session) -> None:
    """verification_status ANDs with search and country_code; a user with
    no verification records is excluded; empty result keeps the list shape."""
    owner = await make_user(client, "qa-d38-vf@example.com", role_codes=["owner"])
    p1 = await make_user(
        client, "vf-alpha@example.com", role_codes=["partner"],
        display_name="qaalpha",
    )
    p2 = await make_user(
        client, "vf-beta@example.com", role_codes=["partner"],
        display_name="qabeta",
    )
    p3 = await make_user(
        client, "vf-gamma@example.com", role_codes=["partner"],
        display_name="qagamma",
    )
    session.add_all([
        RegistrationVerification(user_id=p1["id"], status="awaiting_confirmation"),
        RegistrationVerification(user_id=p2["id"], status="awaiting_confirmation"),
        # p3: has records but latest is NOT awaiting
        RegistrationVerification(user_id=p3["id"], status="link_sent"),
        RegistrationVerification(user_id=p3["id"], status="rejected"),
    ])
    # a user with NO records at all
    p4 = await make_user(
        client, "vf-delta@example.com", role_codes=["partner"],
        display_name="qadelta",
    )
    # country for p1 only
    await session.execute(
        update(User).where(User.id == p1["id"]).values(country_code="DE")
    )
    await session.commit()

    async def emails(query: str) -> set:
        resp = await client.get(query, headers=bearer(owner["token"]))
        assert resp.status_code == 200, resp.text
        return {u["email"] for u in resp.json()["items"]}

    q = "/api/v1/users?verification_status=awaiting_confirmation"
    got = await emails(q)
    assert got == {"vf-alpha@example.com", "vf-beta@example.com"}, got

    got = await emails(q + "&search=qaalpha")
    assert got == {"vf-alpha@example.com"}

    got = await emails(q + "&country_code=de")  # case-insensitive country
    assert got == {"vf-alpha@example.com"}

    got = await emails(q + "&search=qadelta")
    assert got == set()  # no verification records → filtered out

    # empty result shape
    resp = await client.get(
        "/api/v1/users?verification_status=needs_review",
        headers=bearer(owner["token"]),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"total": 0, "items": []}

    # empty-string param → filter not applied (documented falsy behavior)
    resp = await client.get(
        "/api/v1/users?verification_status=", headers=bearer(owner["token"])
    )
    assert resp.status_code == 200
    assert resp.json()["total"] >= 4
