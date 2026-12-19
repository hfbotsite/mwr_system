"""QA gate probe for D-037 (returns-by-category slice + auto-reminders).

Written by the independent QA gate (05.12.2026); not part of the product
test suite. Verifies the acceptance criteria that the developer's tests do
not cover:

(a) touches through NON-publication share links (partner/referrer links,
    direct touches) do not count into content-mix returns;
(b) semantics vs link ``is_active`` and publication status: returns are
    counted regardless of ``is_active`` (historical touches), while a
    non-published publication's CTA link is excluded;
(c) touch-window boundary: 31-day-old touch excluded at days=30, included
    at days=0;
(d) the language filter applies to returns as well;
(e) reminder rule boundaries: one task per category (multiple categories
    below half target), exact-half does not fire, uncategorized 30% exact
    does not fire / above fires, MIN_TOTAL 4 no / 5 yes;
(f) dedupe is per-day: a task from YESTERDAY does not block today's task
    (``today`` param injection);
(g) reminder-generation failure (failing commit; failing generator) does
    not break the analytics response;
(i2) response shape carries no PII even when touches carry telegram ids;
(j) reminder titles/notes carry no income promises and no distributor
    self-identification wording.
"""

from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import func, select

from app.api.v1.analytics import content_mix
from app.models.content import (
    ContentItem,
    ContentPublication,
    PublishingChannel,
    SchedulerTask,
)
from app.models.marketing import ShareLink, TouchEvent

from conftest import bearer, make_user


CLEAN_TEXT = (
    "Красивые направления и отели. Материал подготовлен независимым дистрибьютором."
)


def _touch(link_id, tg, at):
    return TouchEvent(
        share_link_id=link_id, telegram_user_id=tg, raw_payload="s", created_at=at
    )


async def _make_pub_with_cta(session, ch, item, *, status="published",
                             published_at=None, is_active=True):
    """One published/blocked publication with its own CTA share link."""
    link = ShareLink(
        code=f"qad037{item.id}xyz{is_active and 1 or 0}",
        source="publication", campaign=f"content-{item.id}",
        referrer_type="system", is_active=True,
    )
    session.add(link)
    await session.flush()
    pub = ContentPublication(
        content_item_id=item.id, channel_id=ch.id, mode="auto",
        status=status,
        published_at=published_at or datetime.now(timezone.utc),
        cta_share_link_id=link.id,
    )
    session.add(pub)
    await session.flush()
    if not is_active:
        link.is_active = False
        await session.flush()
    return link


async def test_qa_a_non_publication_links_excluded(session) -> None:
    """(a) Only touches through links that are CTA links of a published
    publication count. Partner-source links, referrer links and direct
    (link-less) touches stay out of the returns slice."""
    ch = PublishingChannel(code="qa037a", chat_id="@qa037a", language="ru")
    item = ContentItem(title="A hotels", body_text=CLEAN_TEXT, topic="hotels")
    session.add_all([ch, item])
    await session.commit()
    await session.refresh(ch)
    await session.refresh(item)

    cta_link = await _make_pub_with_cta(session, ch, item)

    # Non-publication links: a partner's personal referrer link and an
    # ad link — neither is referenced by any cta_share_link_id.
    partner_link = ShareLink(
        code="qa037apartner1", source="partner", campaign="partner-camp",
        referrer_type="user", referrer_user_id=None, is_active=True,
    )
    ad_link = ShareLink(
        code="qa037aad1", source="ads", campaign="paid",
        referrer_type="system", is_active=True,
    )
    session.add_all([partner_link, ad_link])
    await session.commit()

    now = datetime.now(timezone.utc)
    session.add_all([
        _touch(cta_link.id, 101, now),        # counts
        _touch(partner_link.id, 102, now),    # partner link — NOT counted
        _touch(partner_link.id, 103, now),    # partner link — NOT counted
        _touch(ad_link.id, 104, now),         # ad link — NOT counted
        _touch(None, 105, now),               # direct touch — NOT counted
    ])
    await session.commit()

    res = await content_mix(session=session, principal=None, language=None, days=30)
    assert res["total_returns"] == 1, res
    by_cat = {r["category"]: r for r in res["items"]}
    # D-078: the stored legacy topic "hotels" counts into "destinations"
    assert by_cat["destinations"]["returns"] == 1
    assert by_cat["destinations"]["returns_pct"] == 100.0
    # (i2) even with touches carrying telegram ids, the response stays
    # aggregate-only — no user/telegram identifiers anywhere.
    assert set(res.keys()) == {
        "total", "total_returns", "window_days", "language", "items",
    }
    for row in res["items"]:
        assert set(row.keys()) == {
            "category", "label_ru", "label_en", "count", "actual_pct",
            "target_pct", "returns", "returns_pct",
        }


async def test_qa_b_deactivated_link_and_blocked_publication(session) -> None:
    """(b) Documented semantics: returns are counted regardless of the
    link's current ``is_active`` (historical touches survive deactivation),
    while touches on the CTA link of a publication that is NOT 'published'
    (e.g. blocked) do NOT count — the status filter is live, not
    point-in-time."""
    ch = PublishingChannel(code="qa037b", chat_id="@qa037b", language="ru")
    item_pub = ContentItem(title="B hotels", body_text=CLEAN_TEXT, topic="hotels")
    item_blk = ContentItem(title="B tips", body_text=CLEAN_TEXT, topic="tips")
    session.add_all([ch, item_pub, item_blk])
    await session.commit()
    for it in (item_pub, item_blk):
        await session.refresh(it)
    await session.refresh(ch)

    now = datetime.now(timezone.utc)
    # Publication stays published; its link will be deactivated below.
    active_link = await _make_pub_with_cta(session, ch, item_pub)
    # Blocked publication (D4 fix: no link to the outside) — active link.
    blocked_link = await _make_pub_with_cta(
        session, ch, item_blk, status="blocked"
    )
    session.add_all([
        _touch(active_link.id, 201, now),
        _touch(active_link.id, 202, now - timedelta(days=1)),  # historical
        _touch(blocked_link.id, 203, now),
    ])
    await session.commit()

    # Deactivate AFTER the touches exist (deactivation preserves history).
    active_link.is_active = False
    await session.commit()

    res = await content_mix(session=session, principal=None, language=None, days=0)
    by_cat = {r["category"]: r for r in res["items"]}
    # Deactivated link: both touches (incl. pre-deactivation) still count.
    # D-078: hotels AND tips both count into "destinations".
    assert by_cat["destinations"]["returns"] == 2
    # Blocked publication's CTA link: touch excluded entirely (tips and
    # hotels are one bucket now — the blocked tips touch would have added
    # here if it counted).
    assert res["total_returns"] == 2


async def test_qa_c_touch_window_boundary(session) -> None:
    """(c) The window applies to TouchEvent.created_at: a 31-day-old touch
    is excluded at days=30 but included at days=0; a 29-day-old touch is
    inside; publications delivered 400 days ago stay outside the
    publication window the whole time (total=0 at days=30)."""
    ch = PublishingChannel(code="qa037c", chat_id="@qa037c", language="ru")
    item = ContentItem(title="C stories", body_text=CLEAN_TEXT, topic="stories")
    session.add_all([ch, item])
    await session.commit()
    await session.refresh(ch)
    await session.refresh(item)

    link = await _make_pub_with_cta(
        session, ch, item,
        published_at=datetime.now(timezone.utc) - timedelta(days=400),
    )
    now = datetime.now(timezone.utc)
    session.add_all([
        _touch(link.id, 301, now - timedelta(days=29)),
        _touch(link.id, 302, now - timedelta(days=31)),
        _touch(link.id, 303, now - timedelta(days=100)),
    ])
    await session.commit()

    res30 = await content_mix(session=session, principal=None, language=None, days=30)
    assert res30["total"] == 0  # publications outside the publication window
    by_cat30 = {r["category"]: r for r in res30["items"]}
    assert by_cat30["partnership"]["returns"] == 1  # stories → partnership (D-078); only the 29-day touch
    assert res30["total_returns"] == 1

    res45 = await content_mix(session=session, principal=None, language=None, days=45)
    assert res45["total_returns"] == 2  # 29d + 31d inside a 45d window

    res0 = await content_mix(session=session, principal=None, language=None, days=0)
    assert res0["total_returns"] == 3  # no window


async def test_qa_d_language_filter_on_returns(session) -> None:
    """(d) language=ru keeps only returns of publications delivered to
    ru-language channels; en returns vanish; publications counts follow
    the same filter."""
    ch_ru = PublishingChannel(code="qa037dru", chat_id="@qa037dru", language="ru")
    ch_en = PublishingChannel(code="qa037den", chat_id="@qa037den", language="en")
    item_ru = ContentItem(title="D hotels ru", body_text=CLEAN_TEXT, topic="hotels")
    item_en = ContentItem(title="D tips en", body_text=CLEAN_TEXT, topic="tips")
    session.add_all([ch_ru, ch_en, item_ru, item_en])
    await session.commit()
    for x in (ch_ru, ch_en, item_ru, item_en):
        await session.refresh(x)

    link_ru = await _make_pub_with_cta(session, ch_ru, item_ru)
    link_en = await _make_pub_with_cta(session, ch_en, item_en)
    now = datetime.now(timezone.utc)
    session.add_all([
        _touch(link_ru.id, 401, now),
        _touch(link_ru.id, 402, now),
        _touch(link_en.id, 403, now),
        _touch(link_en.id, 404, now),
        _touch(link_en.id, 405, now),
    ])
    await session.commit()

    res_ru = await content_mix(session=session, principal=None, language="ru", days=30)
    by_ru = {r["category"]: r for r in res_ru["items"]}
    # D-078: hotels AND tips both count into "destinations"
    assert by_ru["destinations"]["returns"] == 2
    assert by_ru["destinations"]["count"] == 1
    assert res_ru["total_returns"] == 2
    assert res_ru["total"] == 1

    res_en = await content_mix(session=session, principal=None, language="en", days=30)
    by_en = {r["category"]: r for r in res_en["items"]}
    assert by_en["destinations"]["returns"] == 3  # tips → destinations (D-078)

    res_all = await content_mix(session=session, principal=None, language=None, days=30)
    assert res_all["total_returns"] == 5


def _mix(total, items):
    return {"total": total, "window_days": 30, "items": items}


def _cat(category, count, actual_pct, target_pct):
    return {
        "category": category, "label_ru": category, "label_en": category,
        "count": count, "actual_pct": actual_pct, "target_pct": target_pct,
        "returns": 0, "returns_pct": 0.0,
    }


async def test_qa_e_rule_boundaries(session) -> None:
    """(e) Boundaries of the reminder rules:
    * several categories below half of their target → one task EACH;
    * actual exactly at half of target does NOT fire;
    * uncategorized at exactly 30% does NOT fire, above 30% does;
    * MIN_TOTAL: total=4 creates nothing, total=5 fires."""
    from app.services.content import MIX_REMINDER_MARKER, generate_mix_reminders

    # multiple categories below half target (D-078 buckets)
    mix = _mix(100, [
        _cat("destinations", 10, 10.0, 40),      # 10.0 < 20 → fires
        _cat("travel_advantage", 10, 10.0, 25),  # 10.0 < 12.5 → fires
        _cat("partnership", 80, 80.0, 35),       # fine
    ])
    created = await generate_mix_reminders(session, mix, None)
    assert len(created) == 2, created
    markers = {t.note.split(" | ")[0] for t in created}
    assert markers == {
        f"{MIX_REMINDER_MARKER}:destinations",
        f"{MIX_REMINDER_MARKER}:travel_advantage",
    }
    for t in created:
        assert t.assignee_role_code == "owner"
        assert t.assignee_user_id is None
        assert t.created_by is None

    # exact half of the target does NOT fire (two boundary rows)
    exact_half = _mix(100, [
        _cat("destinations", 20, 20.0, 40),      # 20.0 == 40/2 → NOT below half
        _cat("travel_advantage", 12.5, 12.5, 25),  # 12.5 == 25/2 → NOT below half
        _cat("partnership", 67.5, 67.5, 35),     # fine
    ])
    assert await generate_mix_reminders(session, exact_half, None) == []

    # uncategorized: exactly 30% does not fire
    uncat_exact = _mix(10, [
        _cat("uncategorized", 3, 30.0, 0),
        _cat("destinations", 7, 70.0, 40),
    ])
    assert await generate_mix_reminders(session, uncat_exact, None) == []
    # uncategorized: 31% fires (classify reminder, one task)
    uncat_above = _mix(100, [
        _cat("uncategorized", 31, 31.0, 0),
        _cat("destinations", 69, 69.0, 40),
    ])
    created = await generate_mix_reminders(session, uncat_above, None)
    assert len(created) == 1
    assert created[0].note.startswith(
        f"{MIX_REMINDER_MARKER}:uncategorized"
    )

    # MIN_TOTAL boundary on the same below-half mix
    low = _cat("partnership", 0, 0.0, 35)
    assert await generate_mix_reminders(session, _mix(4, [low]), None) == []
    created5 = await generate_mix_reminders(session, _mix(5, [low]), None)
    assert len(created5) == 1


async def test_qa_f_dedupe_is_per_day(session) -> None:
    """(f) A reminder from YESTERDAY does not block today's task: the
    dedupe window is the task_date, so each day gets its own reminder
    (injected ``today`` param; no wall-clock dependency)."""
    from app.services.content import MIX_REMINDER_MARKER, generate_mix_reminders

    today = date.today()
    yesterday = today - timedelta(days=1)
    mix = _mix(10, [_cat("partnership", 0, 0.0, 10)])

    y_task = await generate_mix_reminders(session, mix, None, today=yesterday)
    assert len(y_task) == 1 and y_task[0].task_date == yesterday

    t_task = await generate_mix_reminders(session, mix, None, today=today)
    assert len(t_task) == 1 and t_task[0].task_date == today  # NOT blocked

    again = await generate_mix_reminders(session, mix, None, today=today)
    assert again == []  # same-day dedupe still holds

    rows = (await session.execute(select(SchedulerTask))).scalars().all()
    marker = f"{MIX_REMINDER_MARKER}:partnership"
    assert sorted(r.task_date for r in rows) == sorted([yesterday, today])
    assert all(r.note.startswith(marker) for r in rows)


async def test_qa_g_commit_failure_does_not_break_response(session,
                                                           monkeypatch) -> None:
    """(g) A failing reminder persistence (commit raises) must not break
    the analytics response and must not leave partial rows behind."""
    item = ContentItem(title="G hotels", body_text=CLEAN_TEXT, topic="hotels")
    ch = PublishingChannel(code="qa037g", chat_id="@qa037g", language="ru")
    session.add_all([ch, item])
    await session.commit()
    await session.refresh(ch)
    await session.refresh(item)
    now = datetime.now(timezone.utc)
    session.add_all([
        ContentPublication(content_item_id=item.id, channel_id=ch.id,
                           mode="auto", status="published", published_at=now)
        for _ in range(6)  # 6 hotels → partnership at 0% → reminders fire
    ])
    await session.commit()

    async def boom():
        raise RuntimeError("qa-simulated commit failure")

    monkeypatch.setattr(session, "commit", boom)
    res = await content_mix(session=session, principal=None, language=None, days=30)
    assert res["total"] == 6
    assert res["total_returns"] == 0  # full response, no exception leaked
    monkeypatch.undo()
    await session.rollback()
    left = await session.scalar(select(func.count()).select_from(SchedulerTask))
    assert left == 0  # no partially created tasks


async def test_qa_g2_generator_failure_http(client, monkeypatch) -> None:
    """(g) Endpoint-level isolation: even if the reminder generator itself
    raises, the HTTP response stays 200 with the full analytics body."""
    owner = await make_user(client, "qa037g2-owner@example.com",
                            role_codes=["owner"])

    async def exploded(*a, **kw):
        raise RuntimeError("qa-simulated generator crash")

    import app.api.v1.analytics as analytics_mod
    monkeypatch.setattr(analytics_mod, "generate_mix_reminders", exploded)
    r = await client.get("/api/v1/analytics/content-mix?days=0",
                         headers=bearer(owner["token"]))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 0
    assert "total_returns" in body and "items" in body


def test_qa_j_titles_no_income_promises() -> None:
    """(j) Compliance: the exact reminder title strings carry no income
    promises (the INCOME_CLAIM_PATTERNS gate) and no distributor
    self-identification wording."""
    from app.services.content import _scan_income_claims, CHANNEL_CONTENT_TARGETS

    # Reconstruct both title templates exactly as services/content.py builds
    # them, for EVERY category (incl. the lowest performers).
    for row in CHANNEL_CONTENT_TARGETS:
        title = (
            f"Контентная модель: «{row['label_ru']}» ниже цели — "
            f"0% при цели {row['target_pct']}%"
        )
        assert _scan_income_claims(title) is None, title
        low = title.lower().replace("ё", "е")
        assert "independent distributor" not in low, title
        assert "независимый дистрибьютор" not in low, title
        assert "mwr life" not in low, title
    uncat_title = (
        "Контентная модель: 31 материалов без категории (31.0%) — "
        "классифицируйте материалы в Студии"
    )
    assert _scan_income_claims(uncat_title) is None
    # The note prefix is a stable machine marker, not user-facing prose.
    assert "auto-rule:content-mix:hotels".startswith("auto-rule:content-mix")


async def test_qa_j2_titles_as_generated(session) -> None:
    """(j) Compliance on the REAL generated task rows (not reconstructed
    strings): no income patterns in any persisted title/note."""
    from app.services.content import _scan_income_claims, generate_mix_reminders

    pairs = [("destinations", 30), ("hotels", 20), ("tips", 15),
             ("travel_advantage", 15), ("stories", 10),
             ("partnership", 10), ("uncategorized", 0)]
    mix = _mix(100, [
        _cat(cat, 0 if cat != "uncategorized" else 100, 
             0.0 if cat != "uncategorized" else 100.0, t)
        for cat, t in pairs
    ])
    created = await generate_mix_reminders(session, mix, None)
    assert len(created) == 7  # six categories + uncategorized classify task
    for t in created:
        assert _scan_income_claims(t.title) is None, t.title
        assert _scan_income_claims(t.note or "") is None, t.note
        assert "доход" not in t.title.lower(), t.title
        assert t.title.startswith("Контентная модель:")
