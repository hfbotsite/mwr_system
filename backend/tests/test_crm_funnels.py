"""Funnel endpoints tests: stage reference, append-only history, PII scoping
(MVP-002)."""

import httpx

from conftest import PROTECTED, bearer, make_user


async def create_team(client, token, name="Funnel Team"):
    return await client.post("/api/v1/teams", json={"name": name}, headers=bearer(token))


async def add_member(client, team_id, user_id, team_role="partner", token=None):
    headers = bearer(token) if token else PROTECTED
    return await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": user_id, "team_role": team_role},
        headers=headers,
    )


async def append_stage(client, token, user_id, funnel_type, stage_code, note=None):
    payload: dict = {"stage_code": stage_code}
    if note is not None:
        payload["note"] = note
    return await client.post(
        f"/api/v1/users/{user_id}/funnel/{funnel_type}/stages",
        json=payload,
        headers=bearer(token),
    )


async def test_stage_reference_17_stages(client: httpx.AsyncClient) -> None:
    partner = await make_user(client, "p-fun@example.com", role_codes=["partner"])

    customer = await client.get(
        "/api/v1/funnels/customer/stages", headers=bearer(partner["token"])
    )
    assert customer.status_code == 200
    body = customer.json()
    assert len(body) == 8
    assert body[0] == {
        "funnel_type": "customer",
        "code": "visitor",
        "position": 1,
        "name_en": "Visitor",
        "name_ru": "Посетитель",
    }
    assert body[-1]["code"] == "mwr_ambassador"
    assert body[-1]["name_ru"] == "Амбассадор MWR"
    assert body[1]["name_ru"] == "Подписчик канала"
    assert [s["position"] for s in body] == list(range(1, 9))

    partner_stages = await client.get(
        "/api/v1/funnels/partner/stages", headers=bearer(partner["token"])
    )
    assert partner_stages.status_code == 200
    assert len(partner_stages.json()) == 9
    assert partner_stages.json()[2]["code"] == "qualified_partner_lead"

    unknown = await client.get(
        "/api/v1/funnels/unknown_type/stages", headers=bearer(partner["token"])
    )
    assert unknown.status_code == 404
    assert unknown.json()["detail"] == "Unknown funnel type"


async def test_analyst_reads_stage_reference_but_not_user_history(
    client: httpx.AsyncClient,
) -> None:
    """PII limitation: funnel:read for analyst covers the reference only."""
    owner = await make_user(client, "owner-fun@example.com", role_codes=["owner"])
    analyst = await make_user(client, "an-fun@example.com", role_codes=["analyst"])
    target = await make_user(client, "target-fun@example.com")

    reference = await client.get(
        "/api/v1/funnels/customer/stages", headers=bearer(analyst["token"])
    )
    assert reference.status_code == 200
    assert len(reference.json()) == 8

    appended = await append_stage(
        client, owner["token"], target["id"], "customer", "subscriber", note="from ad"
    )
    assert appended.status_code == 201, appended.text

    denied = await client.get(
        f"/api/v1/users/{target['id']}/funnel/customer",
        headers=bearer(analyst["token"]),
    )
    assert denied.status_code == 403
    assert denied.json()["detail"] == "Access to this user's CRM data is denied"


async def test_append_stage_validation(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-vf@example.com", role_codes=["owner"])
    target = await make_user(client, "target-vf@example.com")

    bad_stage = await append_stage(
        client, owner["token"], target["id"], "customer", "no_such_stage"
    )
    assert bad_stage.status_code == 422
    assert bad_stage.json()["detail"] == (
        "Unknown stage code for the given funnel type"
    )

    # Stages removed from the reference by D-074 are no longer selectable.
    removed = await append_stage(
        client, owner["token"], target["id"], "customer", "engaged"
    )
    assert removed.status_code == 422

    # A partner-funnel stage code is invalid inside the customer funnel.
    wrong_funnel = await append_stage(
        client, owner["token"], target["id"], "customer", "active_partner"
    )
    assert wrong_funnel.status_code == 422

    unknown_funnel = await append_stage(
        client, owner["token"], target["id"], "unknown_type", "visitor"
    )
    assert unknown_funnel.status_code == 404

    missing_user = await append_stage(
        client, owner["token"], 999999, "customer", "visitor"
    )
    assert missing_user.status_code == 404


async def test_partner_appends_stage_for_own_scope_user_201_stranger_403(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-pp@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-pp@example.com", role_codes=["partner"])
    stranger = await make_user(client, "stranger-pp@example.com")
    lead_user = await make_user(client, "lead-pp@example.com")

    lead = (
        await client.post(
            "/api/v1/leads",
            json={"type": "personal", "user_id": lead_user["id"], "assigned_user_id": partner["id"]},
            headers=PROTECTED,
        )
    ).json()
    assert lead["assigned_user_id"] == partner["id"]

    # Own scope: user with a lead assigned to this partner.
    ok = await append_stage(
        client, partner["token"], lead_user["id"], "customer", "subscriber", note="chat"
    )
    assert ok.status_code == 201, ok.text
    body = ok.json()
    assert body["user_id"] == lead_user["id"]
    assert body["funnel_type"] == "customer"
    assert body["stage_code"] == "subscriber"
    assert body["note"] == "chat"
    assert body["changed_by"] == partner["id"]

    # Stranger without any lead assigned to this partner.
    forbidden = await append_stage(
        client, partner["token"], stranger["id"], "customer", "visitor"
    )
    assert forbidden.status_code == 403


async def test_history_append_only_and_ordered(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-h@example.com", role_codes=["owner"])
    target = await make_user(client, "target-h@example.com")

    first = await append_stage(
        client, owner["token"], target["id"], "partner", "income_interested"
    )
    assert first.status_code == 201
    second = await append_stage(
        client, owner["token"], target["id"], "partner", "business_interested"
    )
    assert second.status_code == 201
    third = await append_stage(
        client, owner["token"], target["id"], "partner", "qualified_partner_lead"
    )
    assert third.status_code == 201

    history = await client.get(
        f"/api/v1/users/{target['id']}/funnel/partner",
        headers=bearer(owner["token"]),
    )
    assert history.status_code == 200
    body = history.json()
    assert [h["stage_code"] for h in body] == [
        "income_interested",
        "business_interested",
        "qualified_partner_lead",
    ]
    assert [h["id"] for h in body] == sorted(h["id"] for h in body)
    assert all(h["changed_by"] == owner["id"] for h in body)

    # No UPDATE/DELETE endpoints on the append-only history → 405.
    put = await client.put(
        f"/api/v1/users/{target['id']}/funnel/partner",
        json={"stage_code": "visitor"},
        headers=bearer(owner["token"]),
    )
    assert put.status_code == 405
    delete = await client.delete(
        f"/api/v1/users/{target['id']}/funnel/partner",
        headers=bearer(owner["token"]),
    )
    assert delete.status_code == 405


async def test_team_manager_access_via_team_membership(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-tmf@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-f@example.com", role_codes=["team_manager"])
    member = await make_user(client, "member-f@example.com", role_codes=["partner"])
    lead_user = await make_user(client, "lead-user-f@example.com")

    team = (await create_team(client, tm["token"])).json()
    assert (await add_member(client, team["id"], member["id"])).status_code == 201
    # Lead of a team member: target user linked, assigned to the member.
    assert (
        await client.post(
            "/api/v1/leads",
            json={
                "type": "personal",
                "user_id": lead_user["id"],
                "assigned_user_id": member["id"],
            },
            headers=PROTECTED,
        )
    ).status_code == 201

    # TM writes a stage for the team-member's lead user.
    ok = await append_stage(
        client, tm["token"], lead_user["id"], "customer", "subscriber"
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["changed_by"] == tm["id"]

    # Reading history of a stranger (not member / no team-assigned lead) → 403.
    outsider_user = await make_user(client, "outsider-f@example.com")
    denied = await client.get(
        f"/api/v1/users/{outsider_user['id']}/funnel/customer",
        headers=bearer(tm["token"]),
    )
    assert denied.status_code == 403


async def test_partner_funnel_write_requires_funnel_write_permission(
    client: httpx.AsyncClient,
) -> None:
    viewer = await make_user(client, "viewer-f@example.com", role_codes=["viewer"])
    target = await make_user(client, "target-vf2@example.com")
    response = await append_stage(
        client, viewer["token"], target["id"], "customer", "visitor"
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Permission required: funnel:write"


async def test_service_principal_appends_stage_changed_by_null(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-svcf@example.com", role_codes=["owner"])
    target = await make_user(client, "target-svcf@example.com")

    appended = await client.post(
        f"/api/v1/users/{target['id']}/funnel/customer/stages",
        json={"stage_code": "visitor"},
        headers=PROTECTED,
    )
    assert appended.status_code == 201, appended.text
    assert appended.json()["changed_by"] is None

    history = await client.get(
        f"/api/v1/users/{target['id']}/funnel/customer", headers=PROTECTED
    )
    assert history.status_code == 200
    assert [h["stage_code"] for h in history.json()] == ["visitor"]
    assert history.json()[0]["changed_by"] is None
