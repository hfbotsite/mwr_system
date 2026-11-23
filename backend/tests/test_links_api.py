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
    # referrer_user_id without the partner role → 422 (neutral detail)
    not_partner = await create_link(
        client, token=owner["token"], referrer_type="partner", referrer_user_id=tm["id"]
    )
    assert not_partner.status_code == 422
    assert not_partner.json()["detail"] == "invalid referrer_user_id"
    # unknown referrer_user_id → 422 (same neutral detail: no existence oracle)
    unknown = await create_link(
        client, token=owner["token"], referrer_type="user", referrer_user_id=999999
    )
    assert unknown.status_code == 422
    assert unknown.json()["detail"] == "invalid referrer_user_id"
    # valid partner referrer → 201 (owner may create on behalf of any partner)
    ok = await create_link(
        client,
        token=owner["token"],
        referrer_type="partner",
        referrer_user_id=partner["id"],
    )
    assert ok.status_code == 201
    assert ok.json()["referrer_user_id"] == int(partner["id"])


async def test_partner_cannot_attribute_to_another_partner(
    client: httpx.AsyncClient,
) -> None:
    """Self-referrer enforcement (review MVP-004a): partner/S&M may
    attribute partner/user links only to themselves — one neutral 422."""
    partner_a = await make_user(client, "p-self@example.com", role_codes=["partner"])
    partner_b = await make_user(client, "p-other@example.com", role_codes=["partner"])

    cross_partner = await create_link(
        client,
        token=partner_a["token"],
        referrer_type="partner",
        referrer_user_id=partner_b["id"],
    )
    assert cross_partner.status_code == 422
    assert cross_partner.json()["detail"] == "invalid referrer_user_id"

    cross_user_type = await create_link(
        client,
        token=partner_a["token"],
        referrer_type="user",
        referrer_user_id=partner_b["id"],
    )
    assert cross_user_type.status_code == 422
    assert cross_user_type.json()["detail"] == "invalid referrer_user_id"

    # referrer_type='user' without referrer_user_id is also not allowed for
    # a partner principal: attribution must point at himself.
    missing = await create_link(
        client, token=partner_a["token"], referrer_type="user"
    )
    assert missing.status_code == 422
    assert missing.json()["detail"] == "invalid referrer_user_id"

    # own id is always fine (partner link → Personal lead of his own)
    own = await create_link(
        client,
        token=partner_a["token"],
        referrer_type="partner",
        referrer_user_id=partner_a["id"],
    )
    assert own.status_code == 201
    assert own.json()["referrer_user_id"] == int(partner_a["id"])

    own_user_type = await create_link(
        client,
        token=partner_a["token"],
        referrer_type="user",
        referrer_user_id=partner_a["id"],
    )
    assert own_user_type.status_code == 201


async def test_sales_manager_cannot_attribute_to_a_foreign_user(
    client: httpx.AsyncClient,
) -> None:
    """sales_manager falls under the same self-referrer rule."""
    partner = await make_user(client, "p-sm@example.com", role_codes=["partner"])
    sm = await make_user(client, "sm-links@example.com", role_codes=["sales_manager"])

    foreign = await create_link(
        client,
        token=sm["token"],
        referrer_type="partner",
        referrer_user_id=partner["id"],
    )
    assert foreign.status_code == 422
    assert foreign.json()["detail"] == "invalid referrer_user_id"

    own = await create_link(
        client,
        token=sm["token"],
        referrer_type="user",
        referrer_user_id=sm["id"],
    )
    assert own.status_code == 201
    assert own.json()["referrer_user_id"] == int(sm["id"])


async def test_share_link_language_literal(client: httpx.AsyncClient) -> None:
    """Only platform locales are accepted (schema Literal, MVP-004a)."""
    owner = await make_user(client, "owner-lang@example.com", role_codes=["owner"])
    bad = await create_link(client, token=owner["token"], language="de")
    assert bad.status_code == 422
    good = await create_link(client, token=owner["token"], language="en")
    assert good.status_code == 201
    assert good.json()["language"] == "en"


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
