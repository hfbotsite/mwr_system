"""Countries reference tests (MVP-004, D-004): seed data, permissions,
filters, owner-managed statuses."""

import httpx

from conftest import PROTECTED, bearer, make_user
from app.models.seed import COUNTRIES


async def test_countries_seed_d004(session) -> None:
    """~60 countries of the D-004 geography, all approved_for_promotion."""
    from sqlalchemy import select

    from app.models.geo import Country

    countries = (await session.execute(select(Country))).scalars().all()
    assert len(countries) == len(COUNTRIES) == 59
    codes = {c.code for c in countries}
    assert len(codes) == len(countries)  # unique ISO codes
    # Key markets of the D-004 geography are present.
    for code in ("RU", "BY", "KZ", "AE", "TR", "TH", "VN", "KH", "CN", "IN"):
        assert code in codes, code
    assert all(c.promotion_status == "approved_for_promotion" for c in countries)
    assert all(c.mwr_availability == "unknown" for c in countries)
    assert all(c.advertising_status == "allowed" for c in countries)
    ru = next(c for c in countries if c.code == "RU")
    assert (ru.name_en, ru.name_ru) == ("Russia", "Россия")


async def test_countries_seed_is_insert_if_missing(session) -> None:
    """Re-running the seed never resets owner-managed statuses."""
    from sqlalchemy import select

    from app.models.geo import Country
    from app.models.seed import seed_countries

    ru = (
        await session.execute(select(Country).where(Country.code == "RU"))
    ).scalar_one()
    ru.promotion_status = "restricted"
    await session.commit()

    await seed_countries(session)

    ru = (
        await session.execute(select(Country).where(Country.code == "RU"))
    ).scalar_one()
    assert ru.promotion_status == "restricted"  # not reset to the default
    total = len((await session.execute(select(Country))).scalars().all())
    assert total == 59


async def test_countries_list_requires_auth(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/countries")).status_code == 401


async def test_countries_read_permission_matrix(
    client: httpx.AsyncClient,
) -> None:
    """countries:read = owner/TM only (matrix v4)."""
    partner = await make_user(client, "p-geo@example.com", role_codes=["partner"])
    analyst = await make_user(client, "a-geo@example.com", role_codes=["analyst"])
    tm = await make_user(client, "tm-geo@example.com", role_codes=["team_manager"])

    assert (await client.get("/api/v1/countries", headers=bearer(partner["token"]))).status_code == 403
    assert (await client.get("/api/v1/countries", headers=bearer(analyst["token"]))).status_code == 403
    response = await client.get("/api/v1/countries", headers=bearer(tm["token"]))
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 59
    codes = {row["code"] for row in body}
    assert {"RU", "TH", "CN"} <= codes


async def test_countries_filter_promotion_status(
    client: httpx.AsyncClient,
) -> None:
    tm = await make_user(client, "tm-geo-filter@example.com", role_codes=["team_manager"])
    base = await client.get("/api/v1/countries", headers=bearer(tm["token"]))
    assert base.status_code == 200
    assert base.json()

    research = await client.get(
        "/api/v1/countries?promotion_status=research", headers=bearer(tm["token"])
    )
    assert research.status_code == 200
    assert research.json() == []  # D-004: everything starts approved

    approved = await client.get(
        "/api/v1/countries?promotion_status=approved_for_promotion",
        headers=bearer(tm["token"]),
    )
    assert len(approved.json()) == 59


async def test_country_create_manage_permission(
    client: httpx.AsyncClient,
) -> None:
    """countries:manage = owner only."""
    tm = await make_user(client, "tm-geo-mng@example.com", role_codes=["team_manager"])
    partner = await make_user(client, "p-geo-mng@example.com", role_codes=["partner"])
    owner = await make_user(client, "owner-geo@example.com", role_codes=["owner"])

    payload = {"code": "JP", "name_en": "Japan", "name_ru": "Япония"}
    assert (
        await client.post("/api/v1/countries", json=payload, headers=bearer(tm["token"]))
    ).status_code == 403
    assert (
        await client.post("/api/v1/countries", json=payload, headers=bearer(partner["token"]))
    ).status_code == 403
    assert (
        await client.post("/api/v1/countries", json=payload, headers=PROTECTED)
    ).status_code == 201  # service principal is trusted
    created = await client.post(
        "/api/v1/countries",
        json={"code": "SG", "name_en": "Singapore", "name_ru": "Сингапур"},
        headers=bearer(owner["token"]),
    )
    assert created.status_code == 201
    body = created.json()
    assert body["code"] == "SG"
    assert body["promotion_status"] == "approved_for_promotion"  # schema default
    assert body["mwr_availability"] == "unknown"


async def test_country_create_validation(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-geo-val@example.com", role_codes=["owner"])
    bad_code = await client.post(
        "/api/v1/countries",
        json={"code": "jp", "name_en": "Japan", "name_ru": "Япония"},
        headers=bearer(owner["token"]),
    )
    assert bad_code.status_code == 422  # ^[A-Z]{2}$
    bad_status = await client.post(
        "/api/v1/countries",
        json={
            "code": "JP",
            "name_en": "Japan",
            "name_ru": "Япония",
            "promotion_status": "everywhere",
        },
        headers=bearer(owner["token"]),
    )
    assert bad_status.status_code == 422
    duplicate = await client.post(
        "/api/v1/countries",
        json={"code": "RU", "name_en": "Russia", "name_ru": "Россия"},
        headers=bearer(owner["token"]),
    )
    assert duplicate.status_code == 409


async def test_country_patch_owner_managed_status(
    client: httpx.AsyncClient,
) -> None:
    """The owner changes statuses of individual countries (D-004)."""
    owner = await make_user(client, "owner-geo-patch@example.com", role_codes=["owner"])
    tm = await make_user(client, "tm-geo-patch@example.com", role_codes=["team_manager"])
    listed = (
        await client.get("/api/v1/countries?promotion_status=approved_for_promotion",
                         headers=bearer(tm["token"]))
    ).json()
    country_id = next(row["id"] for row in listed if row["code"] == "TH")

    assert (
        await client.patch(
            f"/api/v1/countries/{country_id}",
            json={"promotion_status": "research"},
            headers=bearer(tm["token"]),
        )
    ).status_code == 403
    patched = await client.patch(
        f"/api/v1/countries/{country_id}",
        json={"promotion_status": "test_market", "market_priority": 3},
        headers=bearer(owner["token"]),
    )
    assert patched.status_code == 200
    body = patched.json()
    assert body["promotion_status"] == "test_market"
    assert body["market_priority"] == 3
    # The filter now reflects the change.
    test_market = await client.get(
        "/api/v1/countries?promotion_status=test_market", headers=bearer(tm["token"])
    )
    assert [row["code"] for row in test_market.json()] == ["TH"]

    missing = await client.patch(
        "/api/v1/countries/999999",
        json={"promotion_status": "research"},
        headers=bearer(owner["token"]),
    )
    assert missing.status_code == 404


async def test_country_patch_null_non_nullable_rejected(
    client: httpx.AsyncClient,
) -> None:
    """Explicit null for a NOT NULL column → 422 (not 500); nullable
    fields stay clearable (review MVP-004a)."""
    owner = await make_user(client, "owner-geo-null@example.com", role_codes=["owner"])
    country_id = (
        next(
            row["id"]
            for row in (
                await client.get("/api/v1/countries", headers=bearer(owner["token"]))
            ).json()
            if row["code"] == "TH"
        )
    )

    null_status = await client.patch(
        f"/api/v1/countries/{country_id}",
        json={"promotion_status": None},
        headers=bearer(owner["token"]),
    )
    assert null_status.status_code == 422

    null_name = await client.patch(
        f"/api/v1/countries/{country_id}",
        json={"name_en": None},
        headers=bearer(owner["token"]),
    )
    assert null_name.status_code == 422

    # nullable fields: explicit null clears them (200)
    cleared = await client.patch(
        f"/api/v1/countries/{country_id}",
        json={"notes": None, "market_priority": None},
        headers=bearer(owner["token"]),
    )
    assert cleared.status_code == 200
    assert cleared.json()["notes"] is None
    assert cleared.json()["market_priority"] is None

    # the guarded fields were not touched by the failed attempts
    unchanged = (
        await client.get("/api/v1/countries", headers=bearer(owner["token"]))
    ).json()
    th = next(row for row in unchanged if row["code"] == "TH")
    assert th["promotion_status"] == "approved_for_promotion"
