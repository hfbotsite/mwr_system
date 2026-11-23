"""Mentor assignment endpoint tests (MVP-003, ТЗ §4.7 п.4): partner-role
target, closure of the previous open assignment, permissions/scoping."""

from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.identity import User
from app.models.registration import MentorAssignment

from conftest import PROTECTED, bearer, make_user


async def create_team(client, token, name="Mentor Team"):
    return await client.post("/api/v1/teams", json={"name": name}, headers=bearer(token))


async def add_member(client, team_id, user_id, team_role="partner"):
    return await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": user_id, "team_role": team_role},
        headers=PROTECTED,
    )


async def assign_mentor(client, token, user_id, mentor_user_id):
    return await client.post(
        f"/api/v1/users/{user_id}/mentor",
        json={"mentor_user_id": mentor_user_id},
        headers=bearer(token),
    )


async def list_mentors(client, token, user_id):
    return await client.get(
        f"/api/v1/users/{user_id}/mentors", headers=bearer(token)
    )


async def test_mentor_target_must_have_partner_role_422(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-men@example.com", role_codes=["owner"])
    plain_target = await make_user(client, "plain-men@example.com")
    mentor = await make_user(client, "mentor-men@example.com", role_codes=["partner"])

    denied = await assign_mentor(
        client, owner["token"], plain_target["id"], mentor["id"]
    )
    assert denied.status_code == 422
    assert denied.json()["detail"] == "user_id must have the partner role"

    unknown = await assign_mentor(client, owner["token"], 999999, mentor["id"])
    assert unknown.status_code == 404


async def test_mentor_must_exist_and_differ_from_target(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-men2@example.com", role_codes=["owner"])
    target = await make_user(client, "target-men2@example.com", role_codes=["partner"])

    unknown = await assign_mentor(client, owner["token"], target["id"], 999999)
    assert unknown.status_code == 422
    assert unknown.json()["detail"] == "mentor_user_id does not exist"

    self_assigned = await assign_mentor(
        client, owner["token"], target["id"], target["id"]
    )
    assert self_assigned.status_code == 422
    assert self_assigned.json()["detail"] == (
        "mentor_user_id must differ from the target user"
    )


async def test_mentor_reassignment_closes_previous(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-re@example.com", role_codes=["owner"])
    target = await make_user(client, "target-re@example.com", role_codes=["partner"])
    mentor1 = await make_user(client, "mentor1-re@example.com", role_codes=["partner"])
    mentor2 = await make_user(client, "mentor2-re@example.com", role_codes=["partner"])

    first = await assign_mentor(client, owner["token"], target["id"], mentor1["id"])
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["user_id"] == target["id"]
    assert first_body["mentor_user_id"] == mentor1["id"]
    assert first_body["assigned_by"] == owner["id"]
    assert first_body["ended_at"] is None
    assert first_body["end_note"] is None

    second = await assign_mentor(client, owner["token"], target["id"], mentor2["id"])
    assert second.status_code == 201, second.text

    history = await list_mentors(client, owner["token"], target["id"])
    assert history.status_code == 200
    body = history.json()
    assert len(body) == 2

    closed, opened = body
    assert closed["mentor_user_id"] == mentor1["id"]
    assert closed["ended_at"] is not None
    assert closed["end_note"] == "reassigned"
    assert opened["mentor_user_id"] == mentor2["id"]
    assert opened["ended_at"] is None
    assert opened["end_note"] is None

    # Third assignment closes the second one as well (one open row at most).
    mentor3 = await make_user(client, "mentor3-re@example.com", role_codes=["partner"])
    assert (
        await assign_mentor(client, owner["token"], target["id"], mentor3["id"])
    ).status_code == 201
    body = (await list_mentors(client, owner["token"], target["id"])).json()
    assert len(body) == 3
    assert [row["ended_at"] is None for row in body] == [False, False, True]


async def test_mentor_requires_teams_manage_permission(
    client: httpx.AsyncClient,
) -> None:
    partner = await make_user(client, "p-mentor@example.com", role_codes=["partner"])
    target = await make_user(client, "target-mp@example.com", role_codes=["partner"])
    mentor = await make_user(client, "mentor-mp@example.com", role_codes=["partner"])

    denied = await assign_mentor(client, partner["token"], target["id"], mentor["id"])
    assert denied.status_code == 403
    assert denied.json()["detail"] == "Permission required: teams:manage"


async def test_team_manager_assigns_to_team_member_and_reads_history(
    client: httpx.AsyncClient,
) -> None:
    owner = await make_user(client, "owner-mtm@example.com", role_codes=["owner"])
    team_manager = await make_user(
        client, "tm-mentor@example.com", role_codes=["team_manager"]
    )
    member = await make_user(client, "member-mentor@example.com", role_codes=["partner"])
    mentor = await make_user(client, "mentor-mtm@example.com", role_codes=["partner"])
    stranger = await make_user(client, "stranger-mtm@example.com", role_codes=["partner"])

    team = (await create_team(client, owner["token"], "Mentor Scope Team")).json()
    assert (
        await add_member(client, team["id"], team_manager["id"], "manager")
    ).status_code == 201
    assert (await add_member(client, team["id"], member["id"])).status_code == 201

    allowed = await assign_mentor(
        client, team_manager["token"], member["id"], mentor["id"]
    )
    assert allowed.status_code == 201, allowed.text

    # Reading the assignment history: TM in scope, stranger out of scope.
    history = await list_mentors(client, team_manager["token"], member["id"])
    assert history.status_code == 200
    assert len(history.json()) == 1

    denied_read = await list_mentors(client, team_manager["token"], stranger["id"])
    assert denied_read.status_code == 403


async def test_mentor_endpoints_require_auth(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/users/1/mentors")).status_code == 401
    assert (
        await client.post(
            "/api/v1/users/1/mentor", json={"mentor_user_id": 2}
        )
    ).status_code == 401


async def test_only_one_open_assignment_per_user_db_constraint(session) -> None:
    """Partial unique index uq_mentor_open_per_user (MVP-003a): a second
    OPEN assignment row for the same user is rejected at the DB level
    (the assign endpoint's read-then-close is racy under concurrent
    assigns); closed rows do not count against the constraint."""
    target = User(email="orm-open-target@example.com", display_name="orm-target")
    mentor = User(email="orm-open-mentor@example.com", display_name="orm-mentor")
    session.add_all([target, mentor])
    await session.commit()
    # Plain ids: session.rollback() below expires loaded objects, and lazy
    # refresh of an expired attribute cannot run sync IO in an async session.
    target_id, mentor_id = target.id, mentor.id

    session.add(MentorAssignment(user_id=target_id, mentor_user_id=mentor_id))
    await session.commit()

    # Second OPEN row for the same user → IntegrityError.
    session.add(MentorAssignment(user_id=target_id, mentor_user_id=mentor_id))
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()

    # After the open row is closed, a new open row is allowed again.
    first = (
        await session.execute(
            select(MentorAssignment).where(
                MentorAssignment.user_id == target_id
            )
        )
    ).scalar_one()
    first.ended_at = datetime.now(timezone.utc)
    first.end_note = "reassigned"
    session.add(MentorAssignment(user_id=target_id, mentor_user_id=mentor_id))
    await session.commit()

    rows = (
        (
            await session.execute(
                select(MentorAssignment).order_by(MentorAssignment.id)
            )
        )
        .scalars()
        .all()
    )
    assert [row.ended_at is None for row in rows] == [False, True]


async def test_service_principal_assigns_mentor_assigned_by_null(
    client: httpx.AsyncClient,
) -> None:
    target = await make_user(client, "target-svcm@example.com", role_codes=["partner"])
    mentor = await make_user(client, "mentor-svcm@example.com", role_codes=["partner"])

    assigned = await client.post(
        f"/api/v1/users/{target['id']}/mentor",
        json={"mentor_user_id": mentor["id"]},
        headers=PROTECTED,
    )
    assert assigned.status_code == 201, assigned.text
    assert assigned.json()["assigned_by"] is None
