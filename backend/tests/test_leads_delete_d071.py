"""Lead deletion (D-071): the row is removed, scoped, the person's data stays."""

from conftest import bearer, make_user


async def test_delete_lead_requires_auth(client) -> None:
    assert (await client.delete("/api/v1/leads/1")).status_code == 401


async def test_owner_deletes_lead_and_row_is_gone(client) -> None:
    owner = await make_user(client, "owner-del@example.com", role_codes=["owner"])
    first = await client.post(
        "/api/v1/leads", json={"type": "central"}, headers=bearer(owner["token"])
    )
    second = await client.post(
        "/api/v1/leads", json={"type": "central"}, headers=bearer(owner["token"])
    )
    assert first.status_code == 201 and second.status_code == 201
    lead_id = first.json()["id"]
    other_id = second.json()["id"]

    response = await client.delete(
        f"/api/v1/leads/{lead_id}", headers=bearer(owner["token"])
    )
    assert response.status_code == 204

    listed = await client.get("/api/v1/leads", headers=bearer(owner["token"]))
    ids = [lead["id"] for lead in listed.json()]
    assert lead_id not in ids
    assert other_id in ids


async def test_deleted_lead_answers_404_and_person_data_stays(client) -> None:
    owner = await make_user(client, "owner-person@example.com", role_codes=["owner"])
    person = await make_user(client, "person-del@example.com", role_codes=["partner"])
    lead = await client.post(
        "/api/v1/leads",
        json={"type": "central", "user_id": person["id"]},
        headers=bearer(owner["token"]),
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]

    assert (
        await client.delete(
            f"/api/v1/leads/{lead_id}", headers=bearer(owner["token"])
        )
    ).status_code == 204
    again = await client.delete(
        f"/api/v1/leads/{lead_id}", headers=bearer(owner["token"])
    )
    assert again.status_code == 404
    # Deleting the lead does not touch the person behind it.
    me = await client.get("/api/v1/auth/me", headers=bearer(person["token"]))
    assert me.status_code == 200
    assert me.json()["id"] == person["id"]


