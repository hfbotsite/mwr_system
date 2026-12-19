"""Returns-by-category slice + auto-reminders of the channel content model
(owner request 05.12.2026; D-035 Этап D extension, D-037).

Returns: touch events through the publications' CTA campaign links grouped
by the material's category (touch → campaign link → publication → topic).
Reminders: mix deviations create an organizer task for TODAY assigned to
the owner role, at most one per rule per day."""

from datetime import date, datetime, timedelta, timezone

import httpx
from sqlalchemy import select

from app.models.content import ContentItem, ContentPublication, PublishingChannel, SchedulerTask
from app.models.marketing import ShareLink, TouchEvent

from conftest import bearer, make_user


CLEAN_TEXT = (
    "Красивые направления и отели. Материал подготовлен независимым дистрибьютором."
)


def _touch(link_id, tg, at):
    return TouchEvent(
        share_link_id=link_id, telegram_user_id=tg, raw_payload="s",
        created_at=at,
    )


async def test_content_mix_returns_by_category(session) -> None:
    """Touches through CTA campaign links are grouped by the material's
    category; the window applies to the TOUCH time; legacy topics map;
    a category can carry returns while its publications are outside the
    publication window."""
    from app.api.v1.analytics import content_mix

    ch = PublishingChannel(code="telegram_ret", chat_id="@ret", language="ru")
    session.add(ch)
    items = [
        ContentItem(title="Hotels post", body_text=CLEAN_TEXT, topic="hotels"),
        ContentItem(title="Partnership post", body_text=CLEAN_TEXT, topic="partnership"),
        ContentItem(title="Legacy post", body_text=CLEAN_TEXT, topic="travel"),
    ]
    session.add_all(items)
    await session.commit()
    for it in items:
        await session.refresh(it)
    await session.refresh(ch)

    now = datetime.now(timezone.utc)
    link_by_topic = {}
    for it in items:
        link = ShareLink(
            code=f"ret{it.id}abcde", source="publication",
            campaign=f"content-{it.id}", referrer_type="system", is_active=True,
        )
        session.add(link)
        await session.flush()
        session.add(ContentPublication(
            content_item_id=it.id, channel_id=ch.id, mode="auto",
            status="published", published_at=now - timedelta(days=40),
            cta_share_link_id=link.id,
        ))
        link_by_topic[it.topic] = link.id
    await session.commit()

    # touches: hotels 3 (one 40 days old — outside the 30d touch window),
    # partnership 1, legacy travel 2. D-078: hotels and travel both count
    # into "destinations".
    session.add_all([
        _touch(link_by_topic["hotels"], 1, now),
        _touch(link_by_topic["hotels"], 2, now),
        _touch(link_by_topic["hotels"], 3, now - timedelta(days=40)),
        _touch(link_by_topic["partnership"], 4, now),
        _touch(link_by_topic["travel"], 5, now),
        _touch(link_by_topic["travel"], 6, now),
    ])
    await session.commit()

    res = await content_mix(session=session, principal=None, language=None, days=30)
    by_cat = {r["category"]: r for r in res["items"]}
    # publications delivered 40 days ago → outside the 30d publication window
    assert res["total"] == 0
    # returns window is on the touch time → the old hotels touch is
    # excluded (2 fresh hotels + 2 legacy travel → destinations, 1 partnership)
    assert res["total_returns"] == 5
    assert by_cat["destinations"]["returns"] == 4  # hotels + legacy travel
    assert by_cat["partnership"]["returns"] == 1
    assert by_cat["destinations"]["returns_pct"] == 80.0
    assert by_cat["partnership"]["returns_pct"] == 20.0

    # all-time window includes the old touch (3 + 1 + 2)
    res0 = await content_mix(session=session, principal=None, language=None, days=0)
    assert res0["total_returns"] == 6
    # language filter: only ru channels exist → nothing filtered out
    res_ru = await content_mix(session=session, principal=None, language="ru", days=0)
    assert res_ru["total_returns"] == 6


async def test_mix_reminders_created_and_deduped(session) -> None:
    """Mix imbalance → an organizer task for TODAY assigned to the owner
    role; a second call the same day does NOT duplicate; a done task still
    blocks re-creation; small windows and balanced mixes create nothing;
    the uncategorized rule fires above 30%."""
    from app.api.v1.analytics import content_mix
    from app.services.content import (
        MIX_REMINDER_MARKER,
        MIX_REMINDER_MIN_TOTAL,
        generate_mix_reminders,
    )

    ch = PublishingChannel(code="telegram_rem", chat_id="@rem", language="ru")
    session.add(ch)
    items = [
        ContentItem(title=f"Rem hotels {n}", body_text=CLEAN_TEXT, topic="hotels")
        for n in range(6)
    ]
    session.add_all(items)
    await session.commit()
    for it in items:
        await session.refresh(it)
    await session.refresh(ch)
    now = datetime.now(timezone.utc)
    session.add_all([
        ContentPublication(
            content_item_id=it.id, channel_id=ch.id, mode="auto",
            status="published", published_at=now,
        )
        for it in items
    ])
    await session.commit()

    res = await content_mix(session=session, principal=None, language="ru", days=30)
    by_cat = {r["category"]: r for r in res["items"]}
    assert by_cat["partnership"]["actual_pct"] == 0.0
    assert by_cat["destinations"]["actual_pct"] == 100.0

    tasks = (await session.execute(select(SchedulerTask))).scalars().all()
    markers = sorted(t.note.split(" | ")[0] for t in tasks)
    # destinations (hotels merged in, D-078) at 100% is fine; the other two
    # categories are at 0% (< half target) → one reminder per category
    assert markers == sorted(
        f"{MIX_REMINDER_MARKER}:{c}"
        for c in ["travel_advantage", "partnership"]
    ), markers
    partnership = next(t for t in tasks if "partnership" in t.note)
    assert partnership.task_date == date.today()
    assert partnership.assignee_role_code == "owner"
    assert partnership.assignee_user_id is None
    assert "Партнёрская модель" in partnership.title
    assert partnership.is_done is False

    # dedupe: a second call the same day adds nothing
    await content_mix(session=session, principal=None, language="ru", days=30)
    tasks2 = (await session.execute(select(SchedulerTask))).scalars().all()
    assert len(tasks2) == len(tasks)

    # a done task from today still blocks re-creation (one reminder per day)
    partnership.is_done = True
    await session.commit()
    created = await generate_mix_reminders(session, res, None)
    assert created == []
    partnership.is_done = False
    await session.commit()

    # small window: below MIN_TOTAL nothing is created even at 0%
    small = dict(res)
    small["total"] = MIX_REMINDER_MIN_TOTAL - 1
    assert await generate_mix_reminders(session, small, None) == []

    # balanced mix creates nothing (every category >= half of its target)
    balanced = {
        "total": 100, "window_days": 30,
        "items": [
            {"category": c, "label_ru": c, "count": 1, "actual_pct": 100.0,
             "target_pct": t, "returns": 0, "returns_pct": 0.0}
            for c, t in [("destinations", 40),
                         ("travel_advantage", 25), ("partnership", 35)]
        ],
    }
    assert await generate_mix_reminders(session, balanced, None) == []

    # uncategorized rule: >30% without category → classify reminder
    uncat = {
        "total": 10, "window_days": 30,
        "items": [
            {"category": "uncategorized", "label_ru": "Без категории",
             "count": 4, "actual_pct": 40.0, "target_pct": 0,
             "returns": 0, "returns_pct": 0.0},
            {"category": "destinations", "label_ru": "Направления", "count": 6,
             "actual_pct": 60.0, "target_pct": 40, "returns": 0,
             "returns_pct": 0.0},
        ],
    }
    created = await generate_mix_reminders(session, uncat, None)
    assert len(created) == 1
    assert "без категории" in created[0].title


async def test_reminders_visible_in_owner_counters(
    client: httpx.AsyncClient, session
) -> None:
    """End-to-end: the owner opens the dashboard — content-mix deviations
    become today's tasks visible in «Задачи мне» (assignee_role_code
    counting, D-034)."""
    owner = await make_user(client, "owner-rem@example.com", role_codes=["owner"])
    ch = PublishingChannel(code="telegram_rem2", chat_id="@rem2", language="ru")
    session.add(ch)
    items = [
        ContentItem(title=f"Rem2 hotels {n}", body_text=CLEAN_TEXT, topic="hotels")
        for n in range(5)
    ]
    session.add_all(items)
    await session.commit()
    for it in items:
        await session.refresh(it)
    await session.refresh(ch)
    now = datetime.now(timezone.utc)
    session.add_all([
        ContentPublication(
            content_item_id=it.id, channel_id=ch.id, mode="auto",
            status="published", published_at=now,
        )
        for it in items
    ])
    await session.commit()

    mix = await client.get(
        "/api/v1/analytics/content-mix?language=ru&days=30",
        headers=bearer(owner["token"]),
    )
    assert mix.status_code == 200
    assert mix.json()["total"] == 5

    summary = await client.get(
        "/api/v1/content/scheduler/tasks/summary", headers=bearer(owner["token"])
    )
    assert summary.status_code == 200
    # every category at 0% except destinations (hotels merged in, D-078)
    # → 2 reminders today (travel_advantage, partnership)
    assert summary.json()["today_mine"] == 2


async def test_reminder_failure_does_not_break_content_mix(
    client: httpx.AsyncClient, session, monkeypatch
) -> None:
    """D-037 contract: reminder generation failure must never break the
    analytics response (review P3 test gap)."""
    import app.api.v1.analytics as analytics_mod
    from app.services.content import generate_mix_reminders

    owner = await make_user(client, "owner-remfail@example.com", role_codes=["owner"])

    async def boom(*args, **kwargs):
        raise RuntimeError("reminder engine down")

    monkeypatch.setattr(analytics_mod, "generate_mix_reminders", boom)

    r = await client.get(
        "/api/v1/analytics/content-mix?days=30", headers=bearer(owner["token"])
    )
    assert r.status_code == 200
    assert "total_returns" in r.json()
    assert generate_mix_reminders is not None  # patched, real fn untouched
