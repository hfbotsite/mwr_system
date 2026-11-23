"""Share-link endpoint tests (MVP-004, D-015): creation, validations,
scoping, soft deactivation."""

import httpx

from conftest import PROTECTED, bearer, make_user


async def create_link(client, token=None, **overrides):
    payload = {
        "source": "instagram",
        "campaign": "spring_launch",
        "referrer_type": "system",
    }
    payload.update(overrides)
    headers = bearer(token) if token else PROTECTED
    return await client.post("/api/v1/links", json=payload, headers=headers)


async def test_links_require_auth(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/links")).status_code == 401
    assert (
        await client.post("/api/v1/links", json={"source": "instagram",
                                                 "referrer_type": "system"})
    ).status_code == 401


async def test_links_permission_matrix(client: httpx.AsyncClient) -> None:
    """links:manage = owner/TM/partner/sales_manager (matrix v4)."""
    partner = await make_user(client, "p-links@example.com", role_codes=["partner"])
    analyst = await make_user(client, "a-links@example.com", role_codes=["analyst"])
    viewer = await make_user(client, "v-links@example.com", role_codes=["viewer"])

    ok = await create_link(client, token=partner["token"])
    assert ok.status_code == 201, ok.text
    assert (
        await create_link(client, token=analyst["token"])
    ).status_code == 403
    assert (
        await create_link(client, token=viewer["token"])
    ).status_code == 403


async def test_created_link_has_url_with_code(client: httpx.AsyncClient) -> None:
    from app.core.config import get_settings

    owner = await make_user(client, "owner-links@example.com", role_codes=["owner"])
    body = (
        await create_link(
            client,
            token=owner["token"],
            ad_group="stories",
            creative="v2",
            language="ru",
            destination_funnel="customer",
            post="post_42",
            referrer_handle="@travelfan",
        )
    ).json()
    assert len(body["code"]) == 10
    assert body["code"].isalnum()
    assert body["url"] == (
        f"https://t.me/{get_settings().bot_username}?start={body['code']}"
    )
    assert body["source"] == "instagram"
    assert body["campaign"] == "spring_launch"
    assert body["ad_group"] == "stories"
    assert body["creative"] == "v2"
    assert body["language"] == "ru"
    assert body["destination_funnel"] == "customer"
    assert body["post"] == "post_42"
    assert body["referrer_type"] == "system"
    assert body["referrer_user_id"] is None
    assert body["is_active"] is True
    assert body["created_by"] == int(owner["id"])


async def test_partner_referrer_link_requires_partner_role(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-ref@example.com", role_codes=["owner"])
    partner = await make_user(client, "p-ref@example.com", role_codes=["partner"])
    tm = await make_user(client, "tm-ref@example.com", role_codes=["team_manager"])

    # partner referrer without referrer_user_id → 422
    missing = await create_link(client, token=owner["token"], referrer_type="partner")
    assert missing.status_code == 422
    assert missing.json()["detail"] == (
        "referrer_type='partner' requires referrer_user_id"
    )
    # referrer_user_id without the partner role → 422
    not_partner = await create_link(
        client, token=owner["token"], referrer_type="partner", referrer_user_id=tm["id"]
    )
    assert not_partner.status_code == 422
    assert not_partner.json()["detail"] == (
        "referrer_user_id must have the partner role"
    )
    # unknown referrer_user_id → 422
    unknown = await create_link(
        client, token=owner["token"], referrer_type="user", referrer_user_id=999999
    )
    assert unknown.status_code == 422
    assert unknown.json()["detail"] == "referrer_user_id does not exist"
    # valid partner referrer → 201
    ok = await create_link(
        client,
        token=owner["token"],
        referrer_type="partner",
        referrer_user_id=partner["id"],
    )
    assert ok.status_code == 201
    assert ok.json()["referrer_user_id"] == int(partner["id"])


async def test_link_source_validation(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-src@example.com", role_codes=["owner"])
    bad = await create_link(client, token=owner["token"], source="myspace")
    assert bad.status_code == 422
    good = await create_link(client, token=owner["token"], source="telegram")
    assert good.status_code == 201


async def test_links_list_scoping_and_filter(
    client: httpx.AsyncClient,
) -> None:
    """partner sees only own links; owner/TM see all (MVP-004 scope)."""
    partner_a = await make_user(client, "p-a-links@example.com", role_codes=["partner"])
    partner_b = await make_user(client, "p-b-links@example.com", role_codes=["partner"])
    tm = await make_user(client, "tm-links@example.com", role_codes=["team_manager"])

    mine = await create_link(client, token=partner_a["token"], source="instagram")
    other = await create_link(client, token=partner_b["token"], source="youtube")
    assert mine.status_code == 201 and other.status_code == 201

    as_partner = (await client.get("/api/v1/links", headers=bearer(partner_a["token"]))).json()
    assert [row["id"] for row in as_partner] == [mine.json()["id"]]

    as_tm = (await client.get("/api/v1/links", headers=bearer(tm["token"]))).json()
    assert {row["id"] for row in as_tm} == {
        mine.json()["id"], other.json()["id"]
    }

    filtered = await client.get(
        "/api/v1/links?source=youtube", headers=bearer(tm["token"])
    )
    assert [row["id"] for row in filtered.json()] == [other.json()["id"]]

    empty_filter = await client.get(
        "/api/v1/links?source=forum", headers=bearer(tm["token"])
    )
    assert empty_filter.json() == []


async def test_link_deactivate_scoping(client: httpx.AsyncClient) -> None:
    """PATCH {is_active:false}: partner only his own link; others 403/404."""
    partner_a = await make_user(client, "p-da@example.com", role_codes=["partner"])
    partner_b = await make_user(client, "p-db@example.com", role_codes=["partner"])
    link = (
        await create_link(client, token=partner_a["token"])
    ).json()

    foreign = await client.patch(
        f"/api/v1/links/{link['id']}",
        json={"is_active": False},
        headers=bearer(partner_b["token"]),
    )
    assert foreign.status_code == 403
    assert foreign.json()["detail"] == "Access to this share link is denied"

    own = await client.patch(
        f"/api/v1/links/{link['id']}",
        json={"is_active": False},
        headers=bearer(partner_a["token"]),
    )
    assert own.status_code == 200
    assert own.json()["is_active"] is False

    missing = await client.patch(
        "/api/v1/links/999999",
        json={"is_active": False},
        headers=bearer(partner_a["token"]),
    )
    assert missing.status_code == 404
