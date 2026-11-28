"""Campaign expenses tests (MVP-010, D-013 interim): append-only facts in
original currency, per-currency cost aggregation, CPC/CPL, permissions."""

import httpx

from conftest import PROTECTED, bearer, make_user

CLEAN_TEXT = (
    "Красивые направления и отели. Материал подготовлен независимым дистрибьютором."
)


async def setup(client: httpx.AsyncClient) -> dict:
    owner = await make_user(client, "owner-exp@example.com", role_codes=["owner"])
    cm = await make_user(client, "cm-exp@example.com", role_codes=["content_manager"])
    partner = await make_user(client, "p-exp@example.com", role_codes=["partner"])
    link = await client.post(
        "/api/v1/links",
        json={"source": "instagram", "referrer_type": "system", "campaign": "exp-smoke"},
        headers=bearer(owner["token"]),
    )
    assert link.status_code == 201
    item = await client.post(
        "/api/v1/content/items",
        json={"title": "Экспенс", "body_text": CLEAN_TEXT},
        headers=bearer(cm["token"]),
    )
    channel = await client.post(
        "/api/v1/content/channels",
        json={"code": "telegram_exp", "chat_id": "@exp"},
        headers=bearer(owner["token"]),
    )
    pub = await client.post(
        "/api/v1/content/publications",
        json={"content_item_id": item.json()["id"], "channel_id": channel.json()["id"],
              "mode": "auto"},
        headers=bearer(cm["token"]),
    )
    assert pub.json()["status"] == "approved"
    return {"owner": owner, "cm": cm, "partner": partner, "link_id": link.json()["id"]}


async def test_expenses_crud_append_only_and_permissions(client: httpx.AsyncClient) -> None:
    world = await setup(client)
    # create (content:manage — CM and owner; partner → 403)
    first = await client.post(
        "/api/v1/content/expenses",
        json={"share_link_id": world["link_id"], "amount": "12.5",
              "currency": "EUR", "expense_date": "2026-11-01", "note": "ad spend"},
        headers=bearer(world["cm"]["token"]),
    )
    assert first.status_code == 201
    body = first.json()
    assert str(body["amount"]) in ("12.5", "12.50")
    assert body["currency"] == "EUR"
    second = await client.post(
        "/api/v1/content/expenses",
        json={"share_link_id": world["link_id"], "amount": "7.5",
              "currency": "EUR", "expense_date": "2026-11-10"},
        headers=bearer(world["owner"]["token"]),
    )
    assert second.status_code == 201
    partner_post = await client.post(
        "/api/v1/content/expenses",
        json={"share_link_id": world["link_id"], "amount": "1", "currency": "EUR",
              "expense_date": "2026-11-02"},
        headers=bearer(world["partner"]["token"]),
    )
    assert partner_post.status_code == 403  # content:manage отсутствует
    # append-only: PATCH/DELETE → 405; нет методов исправления/удаления
    expense_id = body["id"]
    # Append-only: no PATCH/DELETE routes exist → 404 (path never registered).
    assert (
        await client.patch(
            f"/api/v1/content/expenses/{expense_id}", json={"amount": "99"},
            headers=bearer(world["owner"]["token"]),
        )
    ).status_code == 404
    assert (
        await client.delete(
            f"/api/v1/content/expenses/{expense_id}", headers=bearer(world["owner"]["token"])
        )
    ).status_code == 404
    # list filtered by link
    listed = await client.get(
        "/api/v1/content/expenses", params={"share_link_id": world["link_id"]},
        headers=bearer(world["owner"]["token"]),
    )
    assert listed.status_code == 200 and len(listed.json()) == 2
    # validation: unknown link → 404; bad currency → 422; amount <= 0 → 422
    assert (
        await client.post(
            "/api/v1/content/expenses",
            json={"share_link_id": 999999, "amount": "1", "currency": "EUR",
                  "expense_date": "2026-11-01"},
            headers=bearer(world["owner"]["token"]),
        )
    ).status_code == 404
    assert (
        await client.post(
            "/api/v1/content/expenses",
            json={"share_link_id": world["link_id"], "amount": "1", "currency": "eu",
                  "expense_date": "2026-11-01"},
            headers=bearer(world["owner"]["token"]),
        )
    ).status_code == 422
    assert (
        await client.post(
            "/api/v1/content/expenses",
            json={"share_link_id": world["link_id"], "amount": "0", "currency": "EUR",
                  "expense_date": "2026-11-01"},
            headers=bearer(world["owner"]["token"]),
        )
    ).status_code == 422


async def test_campaign_analytics_cost_by_currency(client: httpx.AsyncClient) -> None:
    world = await setup(client)
    await client.post(
        "/api/v1/content/expenses",
        json={"share_link_id": world["link_id"], "amount": "20", "currency": "EUR",
              "expense_date": "2026-11-01"},
        headers=bearer(world["owner"]["token"]),
    )
    await client.post(
        "/api/v1/content/expenses",
        json={"share_link_id": world["link_id"], "amount": "30", "currency": "EUR",
              "expense_date": "2026-11-05"},
        headers=bearer(world["owner"]["token"]),
    )
    await client.post(
        "/api/v1/content/expenses",
        json={"share_link_id": world["link_id"], "amount": "10", "currency": "USD",
              "expense_date": "2026-11-06"},
        headers=bearer(world["owner"]["token"]),
    )
    resp = await client.get(
        "/api/v1/analytics/campaigns", headers=bearer(world["owner"]["token"])
    )
    assert resp.status_code == 200
    data = resp.json()
    our = next(l for l in data["links"] if l["share_link_id"] == world["link_id"])
    assert float(our["cost_by_currency"]["EUR"]) == 50.0
    assert float(our["cost_by_currency"]["USD"]) == 10.0
    # touches == 0 → CPC null; leads == 0 → CPL null (no division by zero)
    assert our["cpc_by_currency"]["EUR"] is None
    assert our["cpc_by_currency"]["USD"] is None
    assert our["cpl_by_currency"]["EUR"] is None
    assert our["cpl_by_currency"]["USD"] is None
    assert float(data["total_cost_by_currency"]["EUR"]) == 50.0
    assert "D-013" in data["note"]


async def test_expenses_require_auth(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/content/expenses")).status_code == 401
    assert (
        await client.post(
            "/api/v1/content/expenses",
            json={"share_link_id": 1, "amount": "1", "currency": "EUR",
                  "expense_date": "2026-11-01"},
        )
    ).status_code == 401
