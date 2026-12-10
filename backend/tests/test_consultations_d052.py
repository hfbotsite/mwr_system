"""D-052 (owner decision 08.12.2026): a bot interest gives the person a
Central-pool lead; consultations have a status and a queue."""

import datetime as dt

from sqlalchemy import select

from app.models.crm import Lead
from app.models.registration import Consultation
from app.bot import services as bot_services
from conftest import bearer, make_user


async def _bot_user(session, tag: int):
    result = await bot_services.handle_start(
        session, telegram_user_id=500000 + tag, language_code="ru"
    )
    return result.user


async def _leads_of(session, user_id: int) -> list[Lead]:
    return (
        await session.execute(select(Lead).where(Lead.user_id == user_id))
    ).scalars().all()


async def test_consultation_request_creates_a_pool_lead(session) -> None:
    user = await _bot_user(session, 1)
    consultation, _ = await bot_services.request_consultation(session, user.id)

    leads = await _leads_of(session, user.id)
    assert len(leads) == 1
    assert leads[0].type == "central" and leads[0].assigned_user_id is None
    assert consultation.status == "new"


async def test_interest_creates_a_pool_lead_once(session) -> None:
    user = await _bot_user(session, 2)
    for code in ("club_membership", "passive_income"):
        await bot_services.record_menu_intent(session, user.id, code)

    leads = await _leads_of(session, user.id)
    assert len(leads) == 1, "every further interest marks the same lead"
    assert leads[0].type == "central"


async def test_existing_personal_lead_is_kept(session) -> None:
    user = await _bot_user(session, 3)
    session.add(Lead(type="personal", user_id=user.id, assigned_user_id=user.id))
    await session.commit()

    await bot_services.record_menu_intent(session, user.id, "business_opportunity")
    await bot_services.request_consultation(session, user.id)

    leads = await _leads_of(session, user.id)
    assert len(leads) == 1 and leads[0].type == "personal"


async def test_queue_and_leads_over_http(client, session) -> None:
    owner = await make_user(client, "owner-d052@example.com", role_codes=["owner"])
    partner = await make_user(client, "partner-d052@example.com", role_codes=["partner"])
    user = await _bot_user(session, 4)
    await bot_services.record_menu_intent(session, user.id, "club_membership")
    row, _ = await bot_services.request_consultation(session, user.id)
    headers = bearer(owner["token"])

    leads = await client.get("/api/v1/leads", headers=headers)
    mine = [lead for lead in leads.json() if lead["user_id"] == user.id]
    assert mine and mine[0]["interests"] == ["Членство клуба"]
    assert mine[0]["consultation_open"] is True

    queue = await client.get("/api/v1/consultations?status=new", headers=headers)
    assert queue.status_code == 200, queue.text
    item = [c for c in queue.json()["items"] if c["id"] == row.id][0]
    assert item["status"] == "new" and item["interests"] == ["Членство клуба"]
    assert item["telegram_user_id"] == 500004

    # Anonymous calls are rejected; a partner sees the queue only within
    # the scope of their own leads — this request is not theirs.
    anonymous = await client.get("/api/v1/consultations")
    assert anonymous.status_code == 401
    scoped = await client.get("/api/v1/consultations", headers=bearer(partner["token"]))
    assert scoped.status_code in (200, 403)
    if scoped.status_code == 200:
        assert all(c["id"] != row.id for c in scoped.json()["items"])

    bad = await client.patch(
        f"/api/v1/consultations/{row.id}",
        json={"status": "done"}, headers=headers,
    )
    assert bad.status_code == 422
    handled = await client.patch(
        f"/api/v1/consultations/{row.id}",
        json={"status": "handled", "outcome": "presentation", "note": "Позвонили"},
        headers=headers,
    )
    assert handled.status_code == 200, handled.text
    assert handled.json()["status"] == "handled"

    still_new = await client.get("/api/v1/consultations?status=new", headers=headers)
    assert all(c["id"] != row.id for c in still_new.json()["items"])
    done = await client.get("/api/v1/consultations?status=handled", headers=headers)
    assert any(c["id"] == row.id for c in done.json()["items"])
    leads = await client.get("/api/v1/leads", headers=headers)
    assert [lead for lead in leads.json() if lead["user_id"] == user.id][0][
        "consultation_open"
    ] is False
    unknown = await client.patch(
        "/api/v1/consultations/999999", json={"status": "handled"}, headers=headers
    )
    assert unknown.status_code == 404


async def test_old_consultations_count_as_new(session) -> None:
    """Rows created before D-052 carry the column default «new»."""
    user = await _bot_user(session, 5)
    session.add(Consultation(user_id=user.id))
    await session.commit()
    stored = (
        await session.execute(
            select(Consultation).where(Consultation.user_id == user.id)
        )
    ).scalar_one()
    assert stored.status == "new"


async def test_repeated_request_while_open_creates_nothing(session) -> None:
    """D-053: one open request per person; a new one only after handling."""
    user = await _bot_user(session, 6)
    first, created = await bot_services.request_consultation(session, user.id)
    assert created is not None
    again, nothing = await bot_services.request_consultation(session, user.id)
    assert again.id == first.id and nothing is None
    assert len((await session.execute(
        select(Consultation).where(Consultation.user_id == user.id)
    )).scalars().all()) == 1

    first.status = "handled"
    await session.commit()
    fresh, created_again = await bot_services.request_consultation(session, user.id)
    assert fresh.id != first.id and created_again is not None


async def test_queue_shows_one_row_per_person_and_handling_closes_all(
    client, session
) -> None:
    """Requests made before D-053: several open rows of one person give one
    queue row; «handled» closes them all."""
    owner = await make_user(client, "owner-d053@example.com", role_codes=["owner"])
    user = await _bot_user(session, 7)
    first, _ = await bot_services.request_consultation(session, user.id)
    session.add(Consultation(user_id=user.id, status="new"))
    await session.commit()
    headers = bearer(owner["token"])

    queue = await client.get("/api/v1/consultations?status=new", headers=headers)
    mine = [c for c in queue.json()["items"] if c["user_id"] == user.id]
    assert len(mine) == 1 and mine[0]["id"] == first.id
    assert mine[0]["open_requests"] == 2

    handled = await client.patch(
        f"/api/v1/consultations/{first.id}",
        json={"status": "handled", "outcome": "in_progress"},
        headers=headers,
    )
    assert handled.status_code == 200, handled.text
    still_open = (await session.execute(
        select(Consultation).where(
            Consultation.user_id == user.id, Consultation.status == "new"
        )
    )).scalars().all()
    assert still_open == []


async def test_consultation_record_can_be_deleted(client, session) -> None:
    """D-056: a stale record is erased; the person's lead and other rows stay."""
    owner = await make_user(client, "owner-d056@example.com", role_codes=["owner"])
    user = await _bot_user(session, 8)
    row, _ = await bot_services.request_consultation(session, user.id)
    kept, _ = await bot_services.request_consultation(session, user.id)
    assert kept.id == row.id
    headers = bearer(owner["token"])
    assert (await client.get("/api/v1/leads", headers=headers)).status_code == 200

    gone = await client.delete(f"/api/v1/consultations/{row.id}", headers=headers)
    assert gone.status_code == 200, gone.text
    assert gone.json() == {"deleted": row.id}
    assert (
        await session.execute(
            select(Consultation).where(Consultation.id == row.id)
        )
    ).first() is None
    assert len(await _leads_of(session, user.id)) == 1
    unknown = await client.delete("/api/v1/consultations/999999", headers=headers)
    assert unknown.status_code == 404
    anonymous = await client.delete(f"/api/v1/consultations/{row.id}")
    assert anonymous.status_code == 401


async def test_queue_shows_the_zoom_time_and_the_survey_answers(
    client, session
) -> None:
    """D-066 (owner, 09.12.2026): the queue follows the bot survey — the
    booked moment (the client's time) and the answers under the Russian
    names of the questions."""
    from datetime import date, time

    from app.bot import survey_service
    from app.models.identity import BotSurvey

    owner = await make_user(client, "owner-d066@example.com", role_codes=["owner"])
    user = await _bot_user(session, 40)
    session.add(
        BotSurvey(
            user_id=user.id,
            step="result",
            answers={"value": ["v2"], "income_level": ["i4"], "training_form": ["zoom"]},
        )
    )
    await session.commit()
    await survey_service.book_consultation(
        session, user.id, date(2026, 12, 11), time(13, 0), 3
    )
    response = await client.get(
        "/api/v1/consultations?status=new", headers=bearer(owner["token"])
    )
    assert response.status_code == 200
    mine = next(r for r in response.json()["items"] if r["user_id"] == user.id)
    assert mine["consultation_date"].startswith("2026-12-11T13:00")
    assert [(a["question"], a["answer"]) for a in mine["survey"]] == [
        ("Ценность", "Финансовое состояние / карьера"),
        ("Желаемый доход в месяц", "Более 10000$"),
        ("Форма обучения", "Zoom"),
    ]


async def test_handled_requires_the_result_of_the_consultation(client, session) -> None:
    """D-067 (owner, 09.12.2026): «Обработана» is impossible until the
    employee chooses what the consultation ended with."""
    owner = await make_user(client, "owner-d067@example.com", role_codes=["owner"])
    headers = bearer(owner["token"])
    user = await _bot_user(session, 50)
    row, _ = await bot_services.request_consultation(session, user.id)

    refused = await client.patch(
        f"/api/v1/consultations/{row.id}", json={"status": "handled"}, headers=headers
    )
    assert refused.status_code == 422 and "результат" in refused.json()["detail"]
    assert (await client.get("/api/v1/consultations?status=new", headers=headers)
            ).json()["total"] == 1, "the request stays «new»"

    unknown = await client.patch(
        f"/api/v1/consultations/{row.id}",
        json={"status": "handled", "outcome": "nonsense"},
        headers=headers,
    )
    assert unknown.status_code == 422

    done = await client.patch(
        f"/api/v1/consultations/{row.id}",
        json={"status": "handled", "outcome": "payment"},
        headers=headers,
    )
    assert done.status_code == 200 and done.json()["outcome"] == "payment"

    # Back to «new»: the result is cleared and must be chosen again.
    again = await client.patch(
        f"/api/v1/consultations/{row.id}", json={"status": "new"}, headers=headers
    )
    assert again.status_code == 200 and again.json()["outcome"] is None
    assert (await client.patch(
        f"/api/v1/consultations/{row.id}", json={"status": "handled"}, headers=headers
    )).status_code == 422


async def test_lead_carries_the_survey_answers(client, session) -> None:
    """D-066 (owner, 09.12.2026): the leads page shows every answer the
    person gave to the bot survey."""
    from app.models.identity import BotSurvey

    owner = await make_user(client, "owner-d066b@example.com", role_codes=["owner"])
    headers = bearer(owner["token"])
    user = await _bot_user(session, 60)
    session.add(
        BotSurvey(
            user_id=user.id,
            step="result",
            answers={"value": ["v1"], "continent": ["africa"], "city": ["hurghada", "cairo"]},
            # D-068/D-069: pressed «Изучить подробности»; Telegram confirmed.
            channel_opened_at=dt.datetime.now(dt.timezone.utc),
            channel_subscribed_at=dt.datetime.now(dt.timezone.utc),
        )
    )
    await bot_services.record_menu_intent(session, user.id, "travel_user")
    await session.commit()
    response = await client.get("/api/v1/leads", headers=headers)
    assert response.status_code == 200
    lead = next(l for l in response.json() if l["user_id"] == user.id)
    assert lead["channel_subscribed"] is True
    assert lead["consultation_open"] is False
    assert [(a["question"], a["answer"]) for a in lead["survey"]] == [
        ("Ценность", "Любовь / семья / отношения"),
        ("Континент", "Африка"),
        ("Города", "Хургада, Каир"),
    ]
