"""Registration verification endpoint tests (MVP-003): append-only records,
7 statuses, referral_link rule, tracked-date summary, role scoping."""

from datetime import datetime, timezone

import httpx

from app.models.crm import UserFunnelStageHistory

from conftest import PROTECTED, bearer, make_user


def as_utc(value: str) -> datetime:
    """Parse an API datetime string and normalize to UTC.

    SQLite storage strips the UTC offset (naive string), PostgreSQL returns
    an aware UTC datetime — both must compare equal to the same instant.
    """
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


async def create_team(client, token, name="Reg Team"):
    return await client.post("/api/v1/teams", json={"name": name}, headers=bearer(token))


async def add_member(client, team_id, user_id, team_role="partner"):
    return await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": user_id, "team_role": team_role},
        headers=PROTECTED,
    )


async def assign_lead(client, target_user_id, assignee_user_id):
    return await client.post(
        "/api/v1/leads",
        json={
            "type": "personal",
            "user_id": target_user_id,
            "assigned_user_id": assignee_user_id,
        },
        headers=PROTECTED,
    )


async def verify(client, token, user_id, status, note=None, referral_link=None):
    payload: dict = {"status": status}
    if note is not None:
        payload["note"] = note
    if referral_link is not None:
        payload["referral_link"] = referral_link
    return await client.post(
        f"/api/v1/users/{user_id}/registration/status",
        json=payload,
        headers=bearer(token),
    )


async def get_summary(client, token, user_id):
    return await client.get(
        f"/api/v1/users/{user_id}/registration", headers=bearer(token)
    )


async def test_registration_endpoints_require_auth(client: httpx.AsyncClient) -> None:
    assert (
        await client.get("/api/v1/users/1/registration")
    ).status_code == 401
    assert (
        await client.get("/api/v1/users/1/registration/history")
    ).status_code == 401
    assert (
        await client.post(
            "/api/v1/users/1/registration/status", json={"status": "link_sent"}
        )
    ).status_code == 401


async def test_summary_without_records_is_not_started(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-empty@example.com", role_codes=["owner"])
    target = await make_user(client, "target-empty@example.com")

    response = await get_summary(client, owner["token"], target["id"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["current_status"] == "not_started"
    assert body["status_changed_at"] is None
    assert set(body["dates"]) == {
        "first_contact",
        "terms_requested",
        "consultation",
        "referral_link_sent",
        "registration_confirmed",
        "activity_confirmed",
        "last_check",
    }
    assert all(value is None for value in body["dates"].values())
    assert body["loss_reasons"] == []


async def test_full_verification_cycle_all_dates(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-cycle@example.com", role_codes=["owner"])
    target = await make_user(client, "target-cycle@example.com")

    # Funnel history gives first_contact / terms_requested.
    visitor = await client.post(
        f"/api/v1/users/{target['id']}/funnel/customer/stages",
        json={"stage_code": "visitor"},
        headers=bearer(owner["token"]),
    )
    assert visitor.status_code == 201
    membership = await client.post(
        f"/api/v1/users/{target['id']}/funnel/customer/stages",
        json={"stage_code": "membership_interested"},
        headers=bearer(owner["token"]),
    )
    assert membership.status_code == 201

    consultation = await client.post(
        f"/api/v1/users/{target['id']}/consultations",
        json={"summary": "conditions explained"},
        headers=bearer(owner["token"]),
    )
    assert consultation.status_code == 201, consultation.text

    steps = [
        ("link_sent", {"referral_link": "https://mwr.life/u/abc123"}),
        ("awaiting_confirmation", None),
        ("registration_confirmed", None),
        ("active_membership_confirmed", None),
    ]
    created = {}
    for verification_status, extra in steps:
        response = await verify(
            client, owner["token"], target["id"], verification_status,
            **(extra or {}),
        )
        assert response.status_code == 201, response.text
        created[verification_status] = response.json()

    summary = (await get_summary(client, owner["token"], target["id"])).json()
    assert summary["current_status"] == "active_membership_confirmed"
    assert summary["loss_reasons"] == []

    dates = summary["dates"]
    assert dates["first_contact"] == visitor.json()["entered_at"]
    assert dates["terms_requested"] == membership.json()["entered_at"]
    assert dates["consultation"] == consultation.json()["created_at"]
    assert dates["referral_link_sent"] == created["link_sent"]["created_at"]
    assert (
        dates["registration_confirmed"]
        == created["registration_confirmed"]["created_at"]
    )
    assert (
        dates["activity_confirmed"]
        == created["active_membership_confirmed"]["created_at"]
    )
    assert dates["last_check"] == created["active_membership_confirmed"]["created_at"]
    assert (
        summary["status_changed_at"]
        == created["active_membership_confirmed"]["created_at"]
    )


async def test_rejected_note_appears_in_loss_reasons(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-rej@example.com", role_codes=["owner"])
    target = await make_user(client, "target-rej@example.com")

    first = await verify(
        client, owner["token"], target["id"], "rejected", note="price too high"
    )
    assert first.status_code == 201
    second = await verify(
        client, owner["token"], target["id"], "rejected", note="no trust"
    )
    assert second.status_code == 201

    summary = (await get_summary(client, owner["token"], target["id"])).json()
    assert summary["current_status"] == "rejected"
    assert summary["loss_reasons"] == ["price too high", "no trust"]
    assert summary["status_changed_at"] == second.json()["created_at"]

    history = await client.get(
        f"/api/v1/users/{target['id']}/registration/history",
        headers=bearer(owner["token"]),
    )
    assert history.status_code == 200
    assert [h["status"] for h in history.json()] == ["rejected", "rejected"]
    assert [h["note"] for h in history.json()] == ["price too high", "no trust"]


async def test_referral_link_only_with_link_sent_422(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-link@example.com", role_codes=["owner"])
    target = await make_user(client, "target-link@example.com")

    for verification_status in ("not_started", "awaiting_confirmation"):
        response = await verify(
            client,
            owner["token"],
            target["id"],
            verification_status,
            referral_link="https://mwr.life/u/xyz",
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"] == (
            "referral_link is only allowed together with status='link_sent'"
        )

    # link_sent without a link is allowed (the field is nullable).
    ok = await verify(client, owner["token"], target["id"], "link_sent")
    assert ok.status_code == 201
    assert ok.json()["referral_link"] is None


async def test_history_append_only_two_same_status_no_update_delete(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-app@example.com", role_codes=["owner"])
    target = await make_user(client, "target-app@example.com")

    for _ in range(2):
        assert (
            await verify(client, owner["token"], target["id"], "link_sent")
        ).status_code == 201

    history = await client.get(
        f"/api/v1/users/{target['id']}/registration/history",
        headers=bearer(owner["token"]),
    )
    assert history.status_code == 200
    body = history.json()
    assert len(body) == 2
    assert all(h["status"] == "link_sent" for h in body)
    assert [h["id"] for h in body] == sorted(h["id"] for h in body)
    assert all(h["changed_by"] == owner["id"] for h in body)

    # No UPDATE/DELETE endpoints on the append-only records → 405.
    put = await client.put(
        f"/api/v1/users/{target['id']}/registration/history",
        json={"status": "rejected"},
        headers=bearer(owner["token"]),
    )
    assert put.status_code == 405
    delete = await client.delete(
        f"/api/v1/users/{target['id']}/registration/history",
        headers=bearer(owner["token"]),
    )
    assert delete.status_code == 405


async def test_invalid_status_rejected_by_schema(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-inv@example.com", role_codes=["owner"])
    target = await make_user(client, "target-inv@example.com")
    response = await verify(client, owner["token"], target["id"], "confirmed_ok")
    assert response.status_code == 422


async def test_verify_unknown_user_404(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-404@example.com", role_codes=["owner"])
    response = await verify(client, owner["token"], 999999, "link_sent")
    assert response.status_code == 404


async def test_partner_cannot_verify_403(client: httpx.AsyncClient) -> None:
    partner = await make_user(client, "p-noverify@example.com", role_codes=["partner"])
    target = await make_user(client, "target-noverify@example.com")
    assert (
        await assign_lead(client, target["id"], partner["id"])
    ).status_code == 201

    response = await verify(client, partner["token"], target["id"], "link_sent")
    assert response.status_code == 403
    assert response.json()["detail"] == (
        "Permission required: registrations:verify"
    )


async def test_partner_reads_own_scope_user_200_stranger_403(
    client: httpx.AsyncClient,
) -> None:
    partner = await make_user(client, "p-read@example.com", role_codes=["partner"])
    lead_user = await make_user(client, "lead-read@example.com")
    stranger = await make_user(client, "stranger-read@example.com")
    assert (
        await assign_lead(client, lead_user["id"], partner["id"])
    ).status_code == 201

    allowed = await get_summary(client, partner["token"], lead_user["id"])
    assert allowed.status_code == 200
    assert allowed.json()["current_status"] == "not_started"

    history = await client.get(
        f"/api/v1/users/{lead_user['id']}/registration/history",
        headers=bearer(partner["token"]),
    )
    assert history.status_code == 200
    assert history.json() == []

    denied = await get_summary(client, partner["token"], stranger["id"])
    assert denied.status_code == 403
    assert denied.json()["detail"] == "Access to this user's CRM data is denied"


async def test_sales_manager_verify_assigned_201_unassigned_403(
    client: httpx.AsyncClient,
) -> None:
    sales_manager = await make_user(
        client, "sm-verify@example.com", role_codes=["sales_manager"]
    )
    lead_user = await make_user(client, "lead-sm@example.com")
    stranger = await make_user(client, "stranger-sm@example.com")
    assert (
        await assign_lead(client, lead_user["id"], sales_manager["id"])
    ).status_code == 201

    allowed = await verify(
        client,
        sales_manager["token"],
        lead_user["id"],
        "link_sent",
        referral_link="https://mwr.life/u/sm1",
    )
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["changed_by"] == sales_manager["id"]

    denied = await verify(client, sales_manager["token"], stranger["id"], "link_sent")
    assert denied.status_code == 403


async def test_team_manager_verify_team_member_201(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-tm@example.com", role_codes=["owner"])
    team_manager = await make_user(
        client, "tm-verify@example.com", role_codes=["team_manager"]
    )
    member = await make_user(client, "member-verify@example.com", role_codes=["partner"])

    team = (await create_team(client, owner["token"], "Verify Team")).json()
    assert (
        await add_member(client, team["id"], team_manager["id"], "manager")
    ).status_code == 201
    assert (await add_member(client, team["id"], member["id"])).status_code == 201

    allowed = await verify(
        client, team_manager["token"], member["id"], "awaiting_confirmation"
    )
    assert allowed.status_code == 201, allowed.text

    # Summary readable by TM as well (registrations:read in scope).
    summary = await get_summary(client, team_manager["token"], member["id"])
    assert summary.status_code == 200
    assert summary.json()["current_status"] == "awaiting_confirmation"


async def test_analyst_denied_by_permission(client: httpx.AsyncClient) -> None:
    analyst = await make_user(client, "an-reg@example.com", role_codes=["analyst"])
    target = await make_user(client, "target-an@example.com")

    denied_read = await get_summary(client, analyst["token"], target["id"])
    assert denied_read.status_code == 403
    assert denied_read.json()["detail"] == (
        "Permission required: registrations:read"
    )

    denied_verify = await verify(client, analyst["token"], target["id"], "link_sent")
    assert denied_verify.status_code == 403
    assert denied_verify.json()["detail"] == (
        "Permission required: registrations:verify"
    )


async def test_service_principal_verify_changed_by_null(
    client: httpx.AsyncClient,
) -> None:
    target = await make_user(client, "target-svc@example.com")

    appended = await client.post(
        f"/api/v1/users/{target['id']}/registration/status",
        json={"status": "link_sent", "referral_link": "https://mwr.life/u/bot"},
        headers=PROTECTED,
    )
    assert appended.status_code == 201, appended.text
    assert appended.json()["changed_by"] is None

    summary = await client.get(
        f"/api/v1/users/{target['id']}/registration", headers=PROTECTED
    )
    assert summary.status_code == 200
    assert summary.json()["current_status"] == "link_sent"
    assert summary.json()["dates"]["referral_link_sent"] is not None


async def test_needs_review_appended_history_and_current_status(
    client: httpx.AsyncClient,
) -> None:
    """needs_review (ТЗ §4.9): append, history, current status; not a loss
    reason (only `rejected` notes feed loss_reasons)."""
    owner = await make_user(client, "owner-review@example.com", role_codes=["owner"])
    target = await make_user(client, "target-review@example.com")

    appended = await verify(
        client, owner["token"], target["id"], "needs_review", note="docs conflict"
    )
    assert appended.status_code == 201, appended.text
    body = appended.json()
    assert body["status"] == "needs_review"
    assert body["note"] == "docs conflict"

    summary = (await get_summary(client, owner["token"], target["id"])).json()
    assert summary["current_status"] == "needs_review"
    assert summary["status_changed_at"] == body["created_at"]
    assert summary["loss_reasons"] == []

    history = await client.get(
        f"/api/v1/users/{target['id']}/registration/history",
        headers=bearer(owner["token"]),
    )
    assert history.status_code == 200
    assert [h["status"] for h in history.json()] == ["needs_review"]


async def test_terms_requested_is_earliest_customer_membership_interested(
    client: httpx.AsyncClient,
    session_factory,
) -> None:
    """dates.terms_requested = MIN over customer-funnel membership_interested.

    min() semantics (the later row is inserted FIRST), and the funnel_type
    filter (MVP-003a): a partner-funnel row with an earlier date is ignored.
    """
    owner = await make_user(client, "owner-terms@example.com", role_codes=["owner"])
    target = await make_user(client, "target-terms@example.com")

    async with session_factory() as db:
        db.add_all(
            [
                # Partner-funnel row with the earliest date → must NOT count.
                UserFunnelStageHistory(
                    user_id=target["id"],
                    funnel_type="partner",
                    stage_code="membership_interested",
                    entered_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                ),
                UserFunnelStageHistory(
                    user_id=target["id"],
                    funnel_type="customer",
                    stage_code="membership_interested",
                    entered_at=datetime(2026, 3, 1, tzinfo=timezone.utc),
                ),
                UserFunnelStageHistory(
                    user_id=target["id"],
                    funnel_type="customer",
                    stage_code="membership_interested",
                    entered_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
                ),
            ]
        )
        await db.commit()

    summary = (await get_summary(client, owner["token"], target["id"])).json()
    assert summary["dates"]["terms_requested"] is not None
    assert as_utc(summary["dates"]["terms_requested"]) == datetime(
        2026, 2, 1, tzinfo=timezone.utc
    )


async def test_backdated_consultation_summary_uses_effective_date(
    client: httpx.AsyncClient,
) -> None:
    """Backdated consultation (consultation_date in the past while created_at
    is now) → dates.consultation = the backdate; naive datetime input is
    interpreted as UTC (MVP-003a); a later default-dated record does not
    shadow it (earliest effective date = coalesce(consultation_date,
    created_at) wins)."""
    owner = await make_user(client, "owner-back@example.com", role_codes=["owner"])
    target = await make_user(client, "target-back@example.com")

    # Naive input → UTC (not the server's local zone).
    backdated = await client.post(
        f"/api/v1/users/{target['id']}/consultations",
        json={"consultation_date": "2026-01-15T10:00:00", "summary": "backdated"},
        headers=bearer(owner["token"]),
    )
    assert backdated.status_code == 201, backdated.text
    assert as_utc(backdated.json()["consultation_date"]) == datetime(
        2026, 1, 15, 10, 0, tzinfo=timezone.utc
    )

    # Aware-UTC input is kept as-is.
    aware = await client.post(
        f"/api/v1/users/{target['id']}/consultations",
        json={"consultation_date": "2026-02-20T12:00:00Z", "summary": "aware"},
        headers=bearer(owner["token"]),
    )
    assert aware.status_code == 201, aware.text
    assert as_utc(aware.json()["consultation_date"]) == datetime(
        2026, 2, 20, 12, 0, tzinfo=timezone.utc
    )

    # Default-dated consultation NOW (later than both backdates).
    default_dated = await client.post(
        f"/api/v1/users/{target['id']}/consultations",
        json={"summary": "today"},
        headers=bearer(owner["token"]),
    )
    assert default_dated.status_code == 201, default_dated.text

    summary = (await get_summary(client, owner["token"], target["id"])).json()
    assert summary["dates"]["consultation"] == backdated.json()["consultation_date"]


async def test_explicit_not_started_after_registration_confirmed(
    client: httpx.AsyncClient,
) -> None:
    """Append-only semantics allow a status 'regression': an explicit
    not_started record after registration_confirmed is a correcting entry,
    not an edit of history."""
    owner = await make_user(client, "owner-ns@example.com", role_codes=["owner"])
    target = await make_user(client, "target-ns@example.com")

    confirmed = await verify(
        client, owner["token"], target["id"], "registration_confirmed"
    )
    assert confirmed.status_code == 201
    assert (
        await get_summary(client, owner["token"], target["id"])
    ).json()["current_status"] == "registration_confirmed"

    reset = await verify(client, owner["token"], target["id"], "not_started")
    assert reset.status_code == 201, reset.text

    summary = (await get_summary(client, owner["token"], target["id"])).json()
    assert summary["current_status"] == "not_started"
    assert summary["status_changed_at"] == reset.json()["created_at"]

    history = await client.get(
        f"/api/v1/users/{target['id']}/registration/history",
        headers=bearer(owner["token"]),
    )
    assert history.status_code == 200
    assert [h["status"] for h in history.json()] == [
        "registration_confirmed",
        "not_started",
    ]
