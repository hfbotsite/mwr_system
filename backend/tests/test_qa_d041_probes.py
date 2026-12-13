"""QA probes for D-041 (independent QA gate; supplements
test_leads_readability.py). Covers: full name chain incl. @telegram step,
multi-team badge sorting + membership removal, central-unassigned nulls,
independent resolution of user_id / assigned_user_id, client-side filter
param non-leakage, LeadOut key surface (no PII beyond names/teams),
empty-list query skip, and scoping-with-names regression."""

import json

import httpx
from sqlalchemy import event, select, text

from app.models.identity import TelegramAccount, User
from app.services.names import resolve_user_names, resolve_user_teams

from conftest import PROTECTED, bearer, make_user
from test_crm_teams import create_team


async def _null_display_name_and_add_tg(
    session, user_id: int, username: str, tg_id: int
) -> None:
    """Force the non-display_name chain: display_name unset + TG username."""
    user = await session.get(User, user_id)
    user.display_name = None
    session.add(
        TelegramAccount(
            user_id=user_id, telegram_user_id=tg_id, username=username
        )
    )
    await session.commit()


async def test_chain_display_name_beats_tg_and_tg_gated_for_non_users_read(
    client: httpx.AsyncClient, session
) -> None:
    owner = await make_user(client, "owner-probe1@example.com", role_codes=["owner"])
    named = await make_user(
        client, "named-probe1@example.com", role_codes=["partner"],
        display_name="Имя Превыше Всех Тг",
    )
    hidden = await make_user(client, "hidden-probe1@example.com", role_codes=["partner"])

    # named: display_name AND tg — display_name must win (owner view).
    await _null_display_name_and_add_tg(session, hidden["id"], "tg_hidden", 9100001)
    session.add(
        TelegramAccount(
            user_id=named["id"], telegram_user_id=9100002, username="tg_lower_prio"
        )
    )
    await session.commit()

    lead_named = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": named["id"]},
        headers=PROTECTED,
    )
    assert lead_named.status_code == 201, lead_named.text
    lead_hidden = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": hidden["id"]},
        headers=PROTECTED,
    )
    assert lead_hidden.status_code == 201, lead_hidden.text

    # Owner (users:read): display_name preferred; @tg when display_name unset.
    owner_view = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    assert owner_view.status_code == 200
    rows = {r["id"]: r for r in owner_view.json()}
    assert rows[lead_named.json()["id"]]["assigned_user_name"] == "Имя Превыше Всех Тг"
    assert rows[lead_hidden.json()["id"]]["assigned_user_name"] == "@tg_hidden"

    # Non-users:read viewer: partner sees ONLY leads assigned to himself —
    # assign one to the hidden partner, then inspect his own row.
    own = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": hidden["id"]},
        headers=PROTECTED,
    )
    assert own.status_code == 201
    partner_view = await client.get("/api/v1/leads", headers=bearer(hidden["token"]))
    assert partner_view.status_code == 200
    prow = next(
        r for r in partner_view.json() if r["id"] == own.json()["id"]
    )
    assert prow["assigned_user_name"] == f"Участник #{hidden['id']}"
    # No email/@tg leakage anywhere in the non-users:read response.
    dumped = json.dumps(partner_view.json(), ensure_ascii=False)
    assert "hidden-probe1@example.com" not in dumped
    assert "@tg_hidden" not in dumped


async def test_multi_team_badge_sorted_and_clears_on_membership_removal(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-probe2@example.com", role_codes=["owner"])
    partner = await make_user(
        client, "multi-probe2@example.com", role_codes=["partner"],
        display_name="Многокомандный Партнёр",
    )
    beta = await create_team(client, owner["token"], "Бета Команда")
    alpha = await create_team(client, owner["token"], "Альфа Команда")
    for team, role in ((beta.json(), "partner"), (alpha.json(), "manager")):
        added = await client.post(
            f"/api/v1/teams/{team['id']}/members",
            json={"user_id": partner["id"], "team_role": role},
            headers=bearer(owner["token"]),
        )
        assert added.status_code == 201, added.text

    lead = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": partner["id"]},
        headers=PROTECTED,
    )
    assert lead.status_code == 201
    lead_id = lead.json()["id"]

    listed = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    row = next(r for r in listed.json() if r["id"] == lead_id)
    # Sorted by team NAME regardless of join order / creation order.
    assert row["assigned_user_teams"] == ["Альфа Команда", "Бета Команда"]

    # Membership removed → badge shrinks; both removed → badge clears.
    removed = await client.delete(
        f"/api/v1/teams/{alpha.json()['id']}/members/{partner['id']}",
        headers=bearer(owner["token"]),
    )
    assert removed.status_code in (200, 204), removed.text
    listed = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    row = next(r for r in listed.json() if r["id"] == lead_id)
    assert row["assigned_user_teams"] == ["Бета Команда"]

    removed = await client.delete(
        f"/api/v1/teams/{beta.json()['id']}/members/{partner['id']}",
        headers=bearer(owner["token"]),
    )
    assert removed.status_code in (200, 204), removed.text
    listed = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    row = next(r for r in listed.json() if r["id"] == lead_id)
    assert row["assigned_user_teams"] == []


async def test_central_unassigned_names_are_null_and_empty(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-probe3@example.com", role_codes=["owner"])
    lead = await client.post(
        "/api/v1/leads", json={"type": "central"}, headers=PROTECTED
    )
    assert lead.status_code == 201
    listed = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    row = next(r for r in listed.json() if r["id"] == lead.json()["id"])
    assert row["assigned_user_id"] is None
    assert row["assigned_user_name"] is None
    assert row["assigned_user_teams"] == []
    assert row["user_id"] is None
    assert row["user_name"] is None


async def test_user_id_and_assignee_resolved_independently(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-probe4@example.com", role_codes=["owner"])
    partner = await make_user(
        client, "assignee-probe4@example.com", role_codes=["partner"],
        display_name="Ответственный П",
    )
    customer = await make_user(
        client, "customer-probe4@example.com", display_name="Клиент К"
    )
    lead = await client.post(
        "/api/v1/leads",
        json={
            "type": "personal",
            "user_id": customer["id"],
            "assigned_user_id": partner["id"],
        },
        headers=PROTECTED,
    )
    assert lead.status_code == 201, lead.text
    listed = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    row = next(r for r in listed.json() if r["id"] == lead.json()["id"])
    assert row["user_id"] == customer["id"]
    assert row["user_name"] == "Клиент К"
    assert row["assigned_user_id"] == partner["id"]
    assert row["assigned_user_name"] == "Ответственный П"


async def test_no_server_side_new_filter_params(client: httpx.AsyncClient) -> None:
    """Server must ignore the UI filter params (client-side filters): the
    response is the full scoped list regardless of query params."""
    owner = await make_user(client, "owner-probe5@example.com", role_codes=["owner"])
    p1 = await make_user(
        client, "p1-probe5@example.com", role_codes=["partner"],
        display_name="Партнёр Один",
    )
    p2 = await make_user(
        client, "p2-probe5@example.com", role_codes=["partner"],
        display_name="Партнёр Два",
    )
    ids = []
    for target in (p1, p2):
        lead = await client.post(
            "/api/v1/leads",
            json={"type": "personal", "assigned_user_id": target["id"]},
            headers=PROTECTED,
        )
        assert lead.status_code == 201
        ids.append(lead.json()["id"])
    central = await client.post(
        "/api/v1/leads", json={"type": "central"}, headers=PROTECTED
    )
    assert central.status_code == 201
    ids.append(central.json()["id"])

    baseline = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    assert sorted(r["id"] for r in baseline.json()) == sorted(ids)

    filtered = await client.get(
        "/api/v1/leads"
        f"?assigned_user_id={p1['id']}&responsible=%D0%9F%D0%B0%D1%80%D1%82"
        "&team=%D0%9D%D0%B5%D1%81%D1%83%D1%89%D0%B5%D1%81%D1%82%D0%B2%D1%83%D1%8E%D1%89%D0%B0%D1%8F"
        "&period=7&user_name=%D0%9F%D0%B0%D1%80%D1%82%D0%BD%D1%91%D1%80",
        headers=bearer(owner["token"]),
    )
    assert filtered.status_code == 200
    assert sorted(r["id"] for r in filtered.json()) == sorted(ids), (
        "server must not implement/leak the client-side UI filters"
    )


async def test_leadout_key_surface_no_extra_pii(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-probe6@example.com", role_codes=["owner"])
    partner = await make_user(
        client, "p-probe6@example.com", role_codes=["partner"],
        display_name="Партнёр Поверхности",
    )
    lead = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": partner["id"]},
        headers=PROTECTED,
    )
    assert lead.status_code == 201
    listed = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    row = listed.json()[0]
    assert set(row.keys()) == {
        "id", "type", "user_id", "assigned_user_id", "assigned_at",
        "created_by", "created_at", "updated_at",
        "user_name", "assigned_user_name", "assigned_user_teams",
        "stage_code", "stage_name_ru",  # D-042
        "interests", "consultation_open",  # D-052 (no personal data)
        "telegram_username", "email", "phone",  # D-057 (None without users:read)
        "source", "source_campaign", "qualified",
        "qualification_basis",  # D-043
        "survey", "channel_subscribed",  # D-066 / D-068-D-069
        "user_locale", "user_country_name",  # D-075
    }


async def test_empty_input_skips_name_queries(session, engine) -> None:
    """Empty leads list → no IN ([]) query from the name helpers."""
    statements: list[str] = []

    def _spy(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _spy)
    try:
        assert await resolve_user_names(session, []) == {}
        assert await resolve_user_names(session, [None, None]) == {}
        assert await resolve_user_teams(session, []) == {}
        assert not statements, f"queries executed for empty input: {statements}"
        # Sanity: a non-empty input does query.
        probe_user = User(
            email="probe-empty@example.com", locale="ru", status="active"
        )
        session.add(probe_user)
        await session.flush()
        uid = probe_user.id
        statements.clear()  # isolate the sanity check from the INSERT
        assert await resolve_user_names(session, [uid]) != {}
        # Non-empty input queries users; User.telegram_accounts is
        # lazy="selectin", so a tg fetch accompanies it (pre-existing).
        assert len(statements) >= 1
        assert any("FROM users" in s for s in statements)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _spy)


async def test_partner_scope_empty_and_names_scoping(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-probe7@example.com", role_codes=["owner"])
    p1 = await make_user(
        client, "p1-probe7@example.com", role_codes=["partner"],
        display_name="Скоуп Один",
    )
    p2 = await make_user(
        client, "p2-probe7@example.com", role_codes=["partner"],
        display_name="Скоуп Два",
    )
    lead2 = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": p2["id"]},
        headers=PROTECTED,
    )
    assert lead2.status_code == 201
    # p1 has no leads yet → empty scoped list (200).
    empty = await client.get("/api/v1/leads", headers=bearer(p1["token"]))
    assert empty.status_code == 200
    assert empty.json() == []

    lead1 = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": p1["id"]},
        headers=PROTECTED,
    )
    assert lead1.status_code == 201
    scoped = await client.get("/api/v1/leads", headers=bearer(p1["token"]))
    assert scoped.status_code == 200
    got = scoped.json()
    assert [r["id"] for r in got] == [lead1.json()["id"]]
    assert got[0]["assigned_user_name"] == "Скоуп Один"
    # p2's lead is invisible to p1 even though it now exists.
    assert all(r["id"] != lead2.json()["id"] for r in got)
    # Owner still sees everything (scope unchanged).
    owner_view = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    owner_ids = {r["id"] for r in owner_view.json()}
    assert {lead1.json()["id"], lead2.json()["id"]} <= owner_ids


async def test_service_principal_list_no_crash_no_email(
    client: httpx.AsyncClient, session
) -> None:
    """GET /leads with the internal service key: enrichment must not call
    user_permissions on a ServicePrincipal (isinstance short-circuit) and
    must not resolve the email step."""
    partner = await make_user(
        client, "p-svc@example.com", role_codes=["partner"],
        display_name="Сервисный Партнёр",
    )
    await _null_display_name_and_add_tg(session, partner["id"], "svc_tg", 9100003)
    svc_user = User(
        email="svc-hidden@example.com", locale="ru", status="active"
    )
    session.add(svc_user)
    await session.commit()
    await session.refresh(svc_user)
    lead = await client.post(
        "/api/v1/leads",
        json={
            "type": "personal",
            "user_id": svc_user.id,
            "assigned_user_id": partner["id"],
        },
        headers=PROTECTED,
    )
    assert lead.status_code == 201
    named2 = await make_user(
        client, "named2-svc@example.com", role_codes=["partner"],
        display_name="Именованный Сервисный",
    )
    lead2 = await client.post(
        "/api/v1/leads",
        json={"type": "personal", "assigned_user_id": named2["id"]},
        headers=PROTECTED,
    )
    assert lead2.status_code == 201
    listed = await client.get("/api/v1/leads", headers=PROTECTED)
    assert listed.status_code == 200, listed.text
    rows = {r["id"]: r for r in listed.json()}
    # Positive control: display_name still resolves for the service key.
    assert rows[lead2.json()["id"]]["assigned_user_name"] == "Именованный Сервисный"
    # Partner with display_name nulled: service principal has no users:read
    # → no @tg / email steps → «Участник #id».
    row = rows[lead.json()["id"]]
    assert row["assigned_user_name"] == f"Участник #{partner['id']}"
    assert row["user_name"] == f"Участник #{svc_user.id}"
    dumped = json.dumps(listed.json(), ensure_ascii=False)
    assert "svc-hidden@example.com" not in dumped
    assert "@svc_tg" not in dumped
