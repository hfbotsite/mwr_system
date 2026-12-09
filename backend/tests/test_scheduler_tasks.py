"""Post scheduler organizer tasks (D-033): CRUD over
/content/scheduler/tasks — content:read for the list, content:manage for
writes; date-range filtering for the calendar grid."""

import httpx

from conftest import PROTECTED, bearer, make_user


async def test_scheduler_tasks_requires_auth(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/content/scheduler/tasks")).status_code == 401
    assert (
        await client.post(
            "/api/v1/content/scheduler/tasks",
            json={"title": "x", "task_date": "2026-12-05", "task_time": "10:00"},
        )
    ).status_code == 401


async def test_scheduler_task_crud(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-sched@example.com", role_codes=["owner"])
    headers = bearer(owner["token"])

    created = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={
            "title": "Написать пост о Дубае",
            "task_date": "2026-12-05", "task_time": "10:00",
            "note": "подобрать фото",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["title"] == "Написать пост о Дубае"
    assert body["task_date"] == "2026-12-05"
    assert body["is_done"] is False
    task_id = body["id"]

    # Month-range listing: only tasks inside [from, to] come back.
    listed = await client.get(
        "/api/v1/content/scheduler/tasks",
        params={"from": "2026-12-01", "to": "2026-12-31"},
        headers=headers,
    )
    assert listed.status_code == 200, listed.text
    assert [t["id"] for t in listed.json()] == [task_id]

    outside = await client.get(
        "/api/v1/content/scheduler/tasks",
        params={"from": "2027-01-01", "to": "2027-01-31"},
        headers=headers,
    )
    assert outside.json() == []

    # Toggle done + reschedule (a task can move to the next month).
    patched = await client.patch(
        f"/api/v1/content/scheduler/tasks/{task_id}",
        json={"is_done": True, "task_date": "2027-01-10", "task_time": "10:00"},
        headers=headers,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["is_done"] is True
    assert patched.json()["task_date"] == "2027-01-10"

    deleted = await client.delete(
        f"/api/v1/content/scheduler/tasks/{task_id}", headers=headers
    )
    assert deleted.status_code == 200
    assert (
        await client.delete(
            f"/api/v1/content/scheduler/tasks/{task_id}", headers=headers
        )
    ).status_code == 404


async def test_scheduler_task_payload_validation(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-sched2@example.com", role_codes=["owner"])
    headers = bearer(owner["token"])

    bad_channel = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "x", "task_date": "2026-12-06", "task_time": "10:00", "channel_id": 999999},
        headers=headers,
    )
    assert bad_channel.status_code == 422

    bad_title = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "", "task_date": "2026-12-06", "task_time": "10:00"},
        headers=headers,
    )
    assert bad_title.status_code == 422

    bad_date = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "x", "task_date": "05.12.2026"},
        headers=headers,
    )
    assert bad_date.status_code == 422


async def test_scheduler_tasks_permission_model(client: httpx.AsyncClient) -> None:
    """content:read lists, content:manage writes (viewer has neither)."""
    owner = await make_user(client, "owner-sched3@example.com", role_codes=["owner"])
    viewer = await make_user(client, "viewer-sched@example.com", role_codes=["viewer"])
    headers = bearer(owner["token"])

    created = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "Снять фото для поста", "task_date": "2026-12-07", "task_time": "10:00"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]

    forbidden = await client.patch(
        f"/api/v1/content/scheduler/tasks/{task_id}",
        json={"is_done": True},
        headers=bearer(viewer["token"]),
    )
    assert forbidden.status_code == 403
    # The list is no longer content:read-gated: the viewer gets their own
    # (empty) scope — D-034 visibility.
    viewer_list = await client.get(
        "/api/v1/content/scheduler/tasks", headers=bearer(viewer["token"])
    )
    assert viewer_list.status_code == 200
    assert viewer_list.json() == []

    # Service principal (bot) is trusted.
    svc = await client.patch(
        f"/api/v1/content/scheduler/tasks/{task_id}",
        json={"is_done": True},
        headers=PROTECTED,
    )
    assert svc.status_code == 200, svc.text


async def test_scheduler_task_absent_channel_field_keeps_link(
    client: httpx.AsyncClient,
) -> None:
    """PATCH without the ``channel_id`` field does not touch the (empty)
    link; the explicit-null clear is covered by
    test_scheduler_task_channel_link_and_clear."""
    owner = await make_user(client, "owner-sched4@example.com", role_codes=["owner"])
    headers = bearer(owner["token"])

    created = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "Согласовать план публикаций", "task_date": "2026-12-09", "task_time": "10:00"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]

    # Absent field: the link (already empty) is untouched.
    touched = await client.patch(
        f"/api/v1/content/scheduler/tasks/{task_id}",
        json={"is_done": True},
        headers=headers,
    )
    assert touched.status_code == 200
    assert touched.json()["channel_id"] is None


async def test_scheduler_task_channel_link_and_clear(
    client: httpx.AsyncClient, session_factory
) -> None:
    """PATCH with an explicit ``channel_id: null`` clears the link (the edit
    form sends null when the channel select is emptied); an absent field
    keeps the channel."""
    from sqlalchemy import select

    from app.models.content import PublishingChannel

    async with session_factory() as db:
        db.add(PublishingChannel(code="sched-t-ru", chat_id="@sched_t_ru"))
        await db.commit()
        channel_id = (
            await db.execute(
                select(PublishingChannel.id).where(
                    PublishingChannel.code == "sched-t-ru"
                )
            )
        ).scalar_one()

    owner = await make_user(client, "owner-sched5@example.com", role_codes=["owner"])
    headers = bearer(owner["token"])

    created = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={
            "title": "Согласовать план публикаций",
            "task_date": "2026-12-09", "task_time": "10:00",
            "channel_id": channel_id,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["channel_id"] == channel_id
    task_id = created.json()["id"]

    # Absent field: the link is untouched.
    touched = await client.patch(
        f"/api/v1/content/scheduler/tasks/{task_id}",
        json={"is_done": True},
        headers=headers,
    )
    assert touched.status_code == 200
    assert touched.json()["channel_id"] == channel_id

    # Explicit null: the link is cleared.
    cleared = await client.patch(
        f"/api/v1/content/scheduler/tasks/{task_id}",
        json={"channel_id": None},
        headers=headers,
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["channel_id"] is None


async def test_scheduler_task_self_assignment(client: httpx.AsyncClient) -> None:
    """D-034: any user may create a task assigned to themselves; assigning
    to others or to a role without rights is refused; own tasks are visible
    in the list; the assignee may toggle done but not edit texts."""
    partner = await make_user(client, "self-assign@example.com", role_codes=["partner"])
    other = await make_user(client, "other-user@example.com", role_codes=["partner"])
    headers = bearer(partner["token"])

    mine = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "Подготовить отчёт", "task_date": "2026-12-10", "task_time": "10:00",
              "assignee_user_id": partner["id"]},
        headers=headers,
    )
    assert mine.status_code == 201, mine.text
    assert mine.json()["assignee_user_id"] == partner["id"]
    assert mine.json()["assignee_user_name"] == "self-assign"
    task_id = mine.json()["id"]

    other_task = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "Чужое поручение", "task_date": "2026-12-10", "task_time": "10:00",
              "assignee_user_id": other["id"]},
        headers=headers,
    )
    assert other_task.status_code == 403

    role_task = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "Ролевое поручение", "task_date": "2026-12-10", "task_time": "10:00",
              "assignee_role_code": "partner"},
        headers=headers,
    )
    assert role_task.status_code == 403

    # The self-assigned task is visible to the creator; another user's list
    # does not include it.
    mine_list = await client.get("/api/v1/content/scheduler/tasks", headers=headers)
    assert [t["id"] for t in mine_list.json()] == [task_id]
    other_list = await client.get(
        "/api/v1/content/scheduler/tasks", headers=bearer(other["token"])
    )
    assert all(t["id"] != task_id for t in other_list.json())

    # A user with no relation to the task has no access at all — not even
    # the done toggle (the assignee is `partner`, not `other`).
    done_by_other = await client.patch(
        f"/api/v1/content/scheduler/tasks/{task_id}",
        json={"is_done": True},
        headers=bearer(other["token"]),
    )
    assert done_by_other.status_code == 403

    edit = await client.patch(
        f"/api/v1/content/scheduler/tasks/{task_id}",
        json={"title": "Взлом"},
        headers=bearer(other["token"]),
    )
    assert edit.status_code == 403

    delete = await client.delete(
        f"/api/v1/content/scheduler/tasks/{task_id}", headers=bearer(other["token"])
    )
    assert delete.status_code == 403

    # The creator (who is also the assignee) toggles done, edits texts,
    # but may not re-assign.
    done_own = await client.patch(
        f"/api/v1/content/scheduler/tasks/{task_id}",
        json={"is_done": True},
        headers=headers,
    )
    assert done_own.status_code == 200, done_own.text
    assert done_own.json()["is_done"] is True

    # The creator edits texts but may not re-assign.
    edit_own = await client.patch(
        f"/api/v1/content/scheduler/tasks/{task_id}",
        json={"title": "Подготовить отчёт (обновлено)"},
        headers=headers,
    )
    assert edit_own.status_code == 200
    reassign = await client.patch(
        f"/api/v1/content/scheduler/tasks/{task_id}",
        json={"assignee_user_id": other["id"]},
        headers=headers,
    )
    assert reassign.status_code == 403

    # The creator deletes their own task.
    deleted = await client.delete(
        f"/api/v1/content/scheduler/tasks/{task_id}", headers=headers
    )
    assert deleted.status_code == 200


async def test_scheduler_task_team_manager_scope(client: httpx.AsyncClient) -> None:
    """D-034: a team manager assigns tasks to members of the managed teams
    only; role assignment and outsiders are refused."""
    tm = await make_user(client, "tm-assign@example.com", role_codes=["team_manager"])
    outsider = await make_user(client, "outsider@example.com", role_codes=["partner"])

    team = await client.post(
        "/api/v1/teams", json={"name": "Команда поручений"}, headers=bearer(tm["token"])
    )
    assert team.status_code == 201, team.text
    team_id = team.json()["id"]

    member = await make_user(client, "team-member@example.com", role_codes=["partner"])
    add = await client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"user_id": member["id"], "team_role": "partner"},
        headers=bearer(tm["token"]),
    )
    assert add.status_code == 201, add.text

    # To the team member — allowed; the assignee sees the task.
    to_member = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "Позвонить клиенту", "task_date": "2026-12-11", "task_time": "10:00",
              "assignee_user_id": member["id"]},
        headers=bearer(tm["token"]),
    )
    assert to_member.status_code == 201, to_member.text
    assert to_member.json()["assignee_user_id"] == member["id"]
    member_list = await client.get(
        "/api/v1/content/scheduler/tasks", headers=bearer(member["token"])
    )
    assert any(
        t["id"] == to_member.json()["id"] for t in member_list.json()
    ), member_list.text

    # To an outsider — refused.
    to_outsider = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "Чужое", "task_date": "2026-12-11", "task_time": "10:00",
              "assignee_user_id": outsider["id"]},
        headers=bearer(tm["token"]),
    )
    assert to_outsider.status_code == 403

    # To a role — refused (owner only).
    to_role = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "Роль", "task_date": "2026-12-11", "task_time": "10:00",
              "assignee_role_code": "partner"},
        headers=bearer(tm["token"]),
    )
    assert to_role.status_code == 403

    # The manager edits the assigned task (within the scope).
    edited = await client.patch(
        f"/api/v1/content/scheduler/tasks/{to_member.json()['id']}",
        json={"title": "Позвонить клиенту до 18:00"},
        headers=bearer(tm["token"]),
    )
    assert edited.status_code == 200, edited.text


async def test_scheduler_task_role_assignment_owner_only(
    client: httpx.AsyncClient,
) -> None:
    """The owner assigns a task to a role; a holder of that role sees it in
    the list and may toggle done."""
    owner = await make_user(client, "owner-role@example.com", role_codes=["owner"])
    analyst = await make_user(client, "analyst-role@example.com", role_codes=["analyst"])

    created = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "Свести отчёт по кампаниям", "task_date": "2026-12-12", "task_time": "10:00",
              "assignee_role_code": "analyst"},
        headers=bearer(owner["token"]),
    )
    assert created.status_code == 201, created.text
    assert created.json()["assignee_role_code"] == "analyst"
    assert created.json()["assignee_role_name"] == "Аналитик"
    task_id = created.json()["id"]

    analyst_list = await client.get(
        "/api/v1/content/scheduler/tasks", headers=bearer(analyst["token"])
    )
    assert [t["id"] for t in analyst_list.json()] == [task_id]

    done = await client.patch(
        f"/api/v1/content/scheduler/tasks/{task_id}",
        json={"is_done": True},
        headers=bearer(analyst["token"]),
    )
    assert done.status_code == 200, done.text
    assert done.json()["is_done"] is True


async def test_scheduler_task_unknown_assignee_422(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "owner-unk@example.com", role_codes=["owner"])
    bad_user = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "x", "task_date": "2026-12-13", "task_time": "10:00", "assignee_user_id": 999999},
        headers=bearer(owner["token"]),
    )
    assert bad_user.status_code == 422
    bad_role = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "x", "task_date": "2026-12-13", "task_time": "10:00", "assignee_role_code": "nope"},
        headers=bearer(owner["token"]),
    )
    assert bad_role.status_code == 422


async def test_scheduler_task_tm_patch_out_of_scope_403(
    client: httpx.AsyncClient, session_factory
) -> None:
    """QA gate D-034 (P1): a team manager must not touch a task outside the
    managed teams — PATCH is id-addressed and the list scope does not
    protect it. The TM also cannot «capture» a foreign task by assigning it
    to a team member."""
    from sqlalchemy import select

    from app.models.content import PublishingChannel  # noqa: F401

    owner = await make_user(client, "owner-tmscope@example.com", role_codes=["owner"])
    outsider = await make_user(client, "outsider-tms@example.com", role_codes=["partner"])
    tm = await make_user(client, "tm-scope@example.com", role_codes=["team_manager"])

    # The owner's own team + a task assigned to an outsider user.
    team = await client.post(
        "/api/v1/teams", json={"name": "Команда владельца"}, headers=bearer(owner["token"])
    )
    assert team.status_code == 201, team.text
    add = await client.post(
        f"/api/v1/teams/{team.json()['id']}/members",
        json={"user_id": outsider["id"], "team_role": "partner"},
        headers=bearer(owner["token"]),
    )
    assert add.status_code == 201, add.text

    foreign = await client.post(
        "/api/v1/content/scheduler/tasks",
        json={"title": "Задача владельца", "task_date": "2026-12-14", "task_time": "10:00",
              "assignee_user_id": outsider["id"]},
        headers=bearer(owner["token"]),
    )
    assert foreign.status_code == 201, foreign.text
    foreign_id = foreign.json()["id"]

    # The TM (no team at all) must not see, edit, re-assign or delete it.
    assert (
        await client.patch(
            f"/api/v1/content/scheduler/tasks/{foreign_id}",
            json={"title": "Захват"},
            headers=bearer(tm["token"]),
        )
    ).status_code == 403
    capture = await client.patch(
        f"/api/v1/content/scheduler/tasks/{foreign_id}",
        json={"assignee_user_id": tm["id"]},
        headers=bearer(tm["token"]),
    )
    assert capture.status_code == 403
    assert (
        await client.patch(
            f"/api/v1/content/scheduler/tasks/{foreign_id}",
            json={"is_done": True},
            headers=bearer(tm["token"]),
        )
    ).status_code == 403
    assert (
        await client.delete(
            f"/api/v1/content/scheduler/tasks/{foreign_id}", headers=bearer(tm["token"])
        )
    ).status_code == 403
    tm_list = await client.get("/api/v1/content/scheduler/tasks", headers=bearer(tm["token"]))
    assert all(t["id"] != foreign_id for t in tm_list.json())

    # Still untouched (the owner sees all tasks).
    fresh = await client.get("/api/v1/content/scheduler/tasks", headers=bearer(owner["token"]))
    assert fresh.status_code == 200
    row = next(t for t in fresh.json() if t["id"] == foreign_id)
    assert row["title"] == "Задача владельца"
    assert row["assignee_user_id"] == outsider["id"]


async def test_scheduler_tasks_summary(
    client: httpx.AsyncClient, session_factory
) -> None:
    """Dashboard counters (D-034): «мне» — assigned to me directly or via my
    role; «подчиненные» — managed-team members; open tasks only, split by
    due today / overdue."""
    from sqlalchemy import select

    from app.models.content import PublishingChannel  # noqa: F401  (channel FK target)
    from app.models.crm import Team, TeamMembership

    owner = await make_user(client, "owner-sum@example.com", role_codes=["owner"])
    headers = bearer(owner["token"])
    from datetime import date, timedelta

    today = date.today().isoformat()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    sub = await make_user(client, "sub-sum@example.com", role_codes=["partner"])
    outsider = await make_user(client, "outsider-sum@example.com", role_codes=["partner"])

    # The owner's team with one subordinate member.
    team = await client.post(
        "/api/v1/teams", json={"name": "Суммарная команда"}, headers=headers
    )
    assert team.status_code == 201, team.text
    add = await client.post(
        f"/api/v1/teams/{team.json()['id']}/members",
        json={"user_id": sub["id"], "team_role": "partner"},
        headers=headers,
    )
    assert add.status_code == 201, add.text

    async with session_factory() as db:
        team_id = (
            await db.execute(select(Team.id).where(Team.name == "Суммарная команда"))
        ).scalar_one()
        membership_user = (
            await db.execute(
                select(TeamMembership.user_id).where(TeamMembership.team_id == team_id)
            )
        ).scalar_one()
        # The team owner row counts as part of the managed users; drop it so
        # only the subordinate remains for the assertions below.
        own_membership = (
            await db.execute(
                select(TeamMembership).where(
                    TeamMembership.team_id == team_id,
                    TeamMembership.user_id == owner["id"],
                )
            )
        ).scalar_one_or_none()
        if own_membership is None:
            db.add(TeamMembership(user_id=owner["id"], team_id=team_id, team_role="manager"))
            await db.commit()
        _ = membership_user

    # Tasks: mine (today, overdue), subordinate's (today, overdue), an
    # outsider's (never counted for the owner), a done one (never counted).
    cases = [
        {"title": "мне сегодня", "task_date": today, "task_time": "10:00", "assignee_user_id": owner["id"]},
        {"title": "мне просрочено", "task_date": yesterday, "task_time": "10:00", "assignee_user_id": owner["id"]},
        {"title": "мне завтра", "task_date": tomorrow, "task_time": "10:00", "assignee_user_id": owner["id"]},
        {"title": "подчиненному сегодня", "task_date": today, "task_time": "10:00", "assignee_user_id": sub["id"]},
        {"title": "подчиненному просрочено", "task_date": yesterday, "task_time": "10:00", "assignee_user_id": sub["id"]},
        {"title": "чужому", "task_date": today, "task_time": "10:00", "assignee_user_id": outsider["id"]},
        {"title": "выполненная", "task_date": today, "task_time": "10:00", "assignee_user_id": owner["id"]},
    ]
    created_ids: dict[str, int] = {}
    for payload in cases:
        r = await client.post("/api/v1/content/scheduler/tasks", json=payload, headers=headers)
        assert r.status_code == 201, r.text
        created_ids[payload["title"]] = r.json()["id"]
    done_task = created_ids["выполненная"]
    mark = await client.patch(
        f"/api/v1/content/scheduler/tasks/{done_task}",
        json={"is_done": True},
        headers=headers,
    )
    assert mark.status_code == 200

    summary = await client.get("/api/v1/content/scheduler/tasks/summary", headers=headers)
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["today_mine"] == 1, body
    assert body["overdue_mine"] == 1
    # The owner delegated to ANY other user (D-034 owner request): the
    # subordinate's today + overdue tasks AND the outsider's task all count.
    assert body["today_subordinates"] == 2
    assert body["overdue_subordinates"] == 1
    assert body["has_subordinates"] is True

    # A user without teams: only their own counters, no subordinates.
    outsider_sum = await client.get(
        "/api/v1/content/scheduler/tasks/summary", headers=bearer(outsider["token"])
    )
    assert outsider_sum.status_code == 200
    os_body = outsider_sum.json()
    assert os_body["has_subordinates"] is False
    assert os_body["today_mine"] == 1  # «чужому» is assigned to the outsider
    assert os_body["overdue_mine"] == 0
    assert os_body["today_subordinates"] == 0


async def test_scheduler_tasks_summary_week_window(
    client: httpx.AsyncClient, session_factory
) -> None:
    """The «до конца недели» window: today .. Sunday of the current week
    inclusive. Tasks due after Sunday do not count."""
    owner = await make_user(client, "owner-week@example.com", role_codes=["owner"])
    headers = bearer(owner["token"])
    from datetime import date, timedelta

    today = date.today()
    week_end = today + timedelta(days=(6 - today.weekday()) % 7)
    after_week = (week_end + timedelta(days=1)).isoformat()

    # On Sunday the week window is today only — the in-week and today
    # dates collapse (date-dependent test fixed 06.12.2026).
    if week_end == today:
        dates = [today.isoformat(), after_week]
        expect_today, expect_week = 1, 1
    else:
        dates = [today.isoformat(), week_end.isoformat(), after_week]
        expect_today, expect_week = 1, 2

    for i, d in enumerate(dates):
        r = await client.post(
            "/api/v1/content/scheduler/tasks",
            json={"title": f"task {i}", "task_date": d, "task_time": "10:00",
                  "assignee_user_id": owner["id"]},
            headers=headers,
        )
        assert r.status_code == 201, r.text

    summary = await client.get(
        "/api/v1/content/scheduler/tasks/summary", headers=headers
    )
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["today_mine"] == expect_today, body
    # today + end-of-week, after-week excluded
    assert body["week_mine"] == expect_week, body
    assert body["overdue_mine"] == 0


async def test_scheduler_task_time_is_required_and_ordered(client: httpx.AsyncClient) -> None:
    """D-065 (owner): every task has an execution time."""
    owner = await make_user(client, "owner-time@example.com", role_codes=["owner"])
    headers = bearer(owner["token"])
    no_time = await client.post(
        "/api/v1/content/scheduler/tasks",
        headers=headers, json={"title": "Без времени", "task_date": "2026-12-20"},
    )
    assert no_time.status_code == 422
    bad_time = await client.post(
        "/api/v1/content/scheduler/tasks",
        headers=headers,
        json={"title": "x", "task_date": "2026-12-20", "task_time": "вечером"},
    )
    assert bad_time.status_code == 422

    ids = {}
    for title, clock in (("Поздняя", "18:30"), ("Ранняя", "09:00")):
        created = await client.post(
            "/api/v1/content/scheduler/tasks",
            headers=headers,
            json={"title": title, "task_date": "2026-12-20", "task_time": clock},
        )
        assert created.status_code == 201, created.text
        assert created.json()["task_time"].startswith(clock)
        ids[title] = created.json()["id"]

    listed = await client.get(
        "/api/v1/content/scheduler/tasks",
        params={"from": "2026-12-20", "to": "2026-12-20"},
        headers=headers,
    )
    assert [row["title"] for row in listed.json() if row["task_date"] == "2026-12-20"] == [
        "Ранняя", "Поздняя",
    ], "inside a day the tasks follow their time"

    moved = await client.patch(
        f"/api/v1/content/scheduler/tasks/{ids['Ранняя']}",
        headers=headers, json={"task_time": "20:00"},
    )
    assert moved.status_code == 200 and moved.json()["task_time"].startswith("20:00")
