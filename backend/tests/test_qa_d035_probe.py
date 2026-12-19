"""QA probe tests for D-035 Этап D (independent QA gate, read-only on product
code). Covers acceptance criteria (a)-(j) and edge cases not covered by the
developer's tests in test_analytics_api.py."""

import httpx
import pytest
from sqlalchemy import select

from conftest import bearer, make_user

from app.models.content import ContentItem, ContentPublication, PublishingChannel
from app.services.content import (
    AUDIENCE_BY_TOPIC,
    CHANNEL_CONTENT_TARGETS,
    classify_content,
)


async def make_item(session, title, body="Материал подготовлен независимым дистрибьютором."):
    item = ContentItem(
        source_id=None,
        external_url=f"https://example.com/qa-{title[:20]}".replace(" ", "-"),
        title=title,
        body_text=body,
        language="ru",
    )
    session.add(item)
    await session.commit()
    await session.refresh(item)
    return item


# --- (a) classification of representative texts -------------------------------


async def test_qa_classify_destinations(session) -> None:
    item = await make_item(
        session, "Топ-10 направлений весны",
        "Лучшие страны и города для маршрута: столицы Европы. Независимый дистрибьютор.",
    )
    topic, audience = classify_content(session, item)
    assert topic == "destinations"
    assert audience == "customer"


async def test_qa_classify_club_to_travel_advantage(session) -> None:
    item = await make_item(
        session, "Travel Advantage: возможности клуба",
        "Членство в клубе и подписка дают скидки на отели. Независимый дистрибьютор.",
    )
    topic, audience = classify_content(session, item)
    assert topic == "travel_advantage"
    assert audience == "customer"


async def test_qa_classify_partnership_partner_audience(session) -> None:
    item = await make_item(
        session, "Как развивать партнёрскую сеть",
        "Приглашайте людей в команду и стройте бизнес вместе. Независимый дистрибьютор.",
    )
    topic, audience = classify_content(session, item)
    assert topic == "partnership"
    assert audience == "partner"


async def test_qa_classify_tips(session) -> None:
    item = await make_item(
        session, "Советы перед поездкой",
        "Чек-лист: виза, багаж, планирование маршрута. Независимый дистрибьютор.",
    )
    topic, audience = classify_content(session, item)
    # D-078: tips are merged into "destinations" (travel ideas).
    assert topic == "destinations"
    assert audience == "customer"


async def test_qa_classify_story(session) -> None:
    item = await make_item(
        session, "Моя история путешествия",
        "Личный опыт и впечатления от поездки в Грузию. Независимый дистрибьютор.",
    )
    topic, audience = classify_content(session, item)
    # D-078: stories are merged into "partnership".
    assert topic == "partnership"
    assert audience == "partner"


async def test_qa_classify_video_word_is_not_a_destination(session) -> None:
    """D-078 review regression: the destinations bucket must not capture
    texts via the substring «иде» inside «видео»/«видение»."""
    item = await make_item(
        session, "Оформите подписку: видео о возможностях платформы",
        "Планирование путешествий для членов клуба. Независимый дистрибьютор.",
    )
    topic, audience = classify_content(session, item)
    assert topic == "travel_advantage"
    assert audience == "customer"

    item2 = await make_item(
        session, "Видео с события клуба и команда",
        "Истории участников и впечатления. Независимый дистрибьютор.",
    )
    topic2, audience2 = classify_content(session, item2)
    assert topic2 == "partnership"
    assert audience2 == "partner"


# --- (b) legacy audience mapping preserved ------------------------------------


def test_qa_legacy_audience_mapping() -> None:
    assert AUDIENCE_BY_TOPIC["business"] == "partner"
    assert AUDIENCE_BY_TOPIC["membership"] == "customer"
    assert AUDIENCE_BY_TOPIC["travel"] == "customer"


# --- (c) percentages: actual sums ~100, target sums 100 ------------------------


def test_qa_targets_sum_to_100() -> None:
    # D-078: three buckets — destinations 40 / travel_advantage 25 /
    # partnership 35.
    assert sum(r["target_pct"] for r in CHANNEL_CONTENT_TARGETS) == 100
    assert len(CHANNEL_CONTENT_TARGETS) == 3


async def test_qa_actual_pct_sums_to_100(session) -> None:
    from app.api.v1.analytics import content_mix

    ch = PublishingChannel(code="qa_pct_ru", chat_id="@qa_pct", language="ru")
    session.add(ch)
    await session.commit()
    await session.refresh(ch)
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    items = []
    for i, topic in enumerate(["hotels", "travel", "business", None]):
        it = ContentItem(
            external_url=f"https://example.com/qa-pct-{i}", title=f"pct {i}",
            body_text="x", topic=topic, language="ru",
        )
        session.add(it)
        items.append(it)
    await session.commit()
    for it in items:
        await session.refresh(it)
    session.add_all([
        ContentPublication(content_item_id=items[0].id, channel_id=ch.id,
                           mode="auto", status="published", published_at=now),
        ContentPublication(content_item_id=items[1].id, channel_id=ch.id,
                           mode="auto", status="published", published_at=now),
        ContentPublication(content_item_id=items[2].id, channel_id=ch.id,
                           mode="auto", status="published", published_at=now),
        ContentPublication(content_item_id=items[3].id, channel_id=ch.id,
                           mode="auto", status="published", published_at=now),
    ])
    await session.commit()

    res = await content_mix(session=session, principal=None, language=None, days=0)
    assert res["total"] == 4
    s = sum(r["actual_pct"] for r in res["items"])
    assert 99.5 <= s <= 100.5, s
    unc = [r for r in res["items"] if r["category"] == "uncategorized"]
    assert len(unc) == 1 and unc[0]["count"] == 1


# --- (d) only published counted: pending/blocked/failed/rejected --------------


async def test_qa_only_published_counted(session) -> None:
    from app.api.v1.analytics import content_mix

    ch = PublishingChannel(code="qa_only_pub", chat_id="@qa_only", language="ru")
    session.add(ch)
    await session.commit()
    await session.refresh(ch)
    item = ContentItem(external_url="https://example.com/qa-only", title="only",
                       body_text="x", topic="hotels", language="ru")
    session.add(item)
    await session.commit()
    await session.refresh(item)
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    session.add_all([
        ContentPublication(content_item_id=item.id, channel_id=ch.id, mode="auto",
                           status="published", published_at=now),
        ContentPublication(content_item_id=item.id, channel_id=ch.id, mode="auto",
                           status="approved"),
        ContentPublication(content_item_id=item.id, channel_id=ch.id, mode="auto",
                           status="pending"),
        ContentPublication(content_item_id=item.id, channel_id=ch.id, mode="auto",
                           status="blocked", blocked_reason="gate"),
        ContentPublication(content_item_id=item.id, channel_id=ch.id, mode="auto",
                           status="failed", blocked_reason="tg down"),
        ContentPublication(content_item_id=item.id, channel_id=ch.id, mode="auto",
                           status="rejected"),
    ])
    await session.commit()
    res = await content_mix(session=session, principal=None, language=None, days=0)
    assert res["total"] == 1
    # D-078: the stored legacy topic "hotels" counts into "destinations"
    assert {r["category"]: r["count"] for r in res["items"]}["destinations"] == 1


# --- (e/f) language filter with no matching channels; days=365; params --------


async def test_qa_language_no_channels(session) -> None:
    from app.api.v1.analytics import content_mix

    res = await content_mix(session=session, principal=None, language="en", days=30)
    assert res["total"] == 0
    assert res["language"] == "en"
    assert all(r["count"] == 0 and r["actual_pct"] == 0.0 for r in res["items"])


async def test_qa_days_365_window(session) -> None:
    from datetime import datetime, timedelta, timezone

    from app.api.v1.analytics import content_mix

    ch = PublishingChannel(code="qa_365", chat_id="@qa365", language="ru")
    session.add(ch)
    await session.commit()
    await session.refresh(ch)
    item = ContentItem(external_url="https://example.com/qa-365", title="d365",
                       body_text="x", topic="tips", language="ru")
    session.add(item)
    await session.commit()
    await session.refresh(item)
    old = datetime.now(timezone.utc) - timedelta(days=200)
    session.add(ContentPublication(content_item_id=item.id, channel_id=ch.id,
                                   mode="auto", status="published", published_at=old))
    await session.commit()
    res365 = await content_mix(session=session, principal=None, language="ru", days=365)
    assert res365["total"] == 1 and res365["window_days"] == 365
    res30 = await content_mix(session=session, principal=None, language="ru", days=30)
    assert res30["total"] == 0


# --- (g) empty data -----------------------------------------------------------


async def test_qa_empty_data(session) -> None:
    from app.api.v1.analytics import content_mix

    res = await content_mix(session=session, principal=None, language=None, days=30)
    assert res["total"] == 0
    assert len(res["items"]) == 3  # no uncategorized row when empty (D-078)
    for r in res["items"]:
        assert r["count"] == 0
        assert r["actual_pct"] == 0.0


# --- (h) RBAC over HTTP: partner 403, owner 200 --------------------------------


@pytest.mark.asyncio
async def test_qa_rbac_partner_403_owner_200(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "qa-mix-owner@example.com", role_codes=["owner"])
    partner = await make_user(client, "qa-mix-partner@example.com", role_codes=["partner"])
    analyst = await make_user(client, "qa-mix-analyst@example.com", role_codes=["analyst"])

    r_partner = await client.get("/api/v1/analytics/content-mix",
                                 headers=bearer(partner["token"]))
    assert r_partner.status_code == 403

    r_owner = await client.get("/api/v1/analytics/content-mix?days=0",
                               headers=bearer(owner["token"]))
    assert r_owner.status_code == 200
    assert r_owner.json()["total"] == 0

    r_analyst = await client.get("/api/v1/analytics/content-mix",
                                 headers=bearer(analyst["token"]))
    assert r_analyst.status_code == 200


@pytest.mark.asyncio
async def test_qa_param_validation(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "qa-param-owner@example.com", role_codes=["owner"])
    h = bearer(owner["token"])
    assert (await client.get("/api/v1/analytics/content-mix?days=366", headers=h)).status_code == 422
    assert (await client.get("/api/v1/analytics/content-mix?days=-1", headers=h)).status_code == 422
    assert (await client.get("/api/v1/analytics/content-mix?language=de", headers=h)).status_code == 422
    assert (await client.get("/api/v1/analytics/content-mix?language=RU", headers=h)).status_code == 422
    assert (await client.get("/api/v1/analytics/content-mix?days=0&language=en", headers=h)).status_code == 200


# --- (i) no PII in response -----------------------------------------------------


@pytest.mark.asyncio
async def test_qa_no_pii_fields(client: httpx.AsyncClient) -> None:
    owner = await make_user(client, "qa-pii-owner@example.com", role_codes=["owner"])
    r = await client.get("/api/v1/analytics/content-mix", headers=bearer(owner["token"]))
    body = r.json()
    assert set(body.keys()) == {
        "total", "total_returns", "window_days", "language", "items",
    }
    for row in body["items"]:
        assert set(row.keys()) == {
            "category", "label_ru", "label_en", "count", "actual_pct",
            "target_pct", "returns", "returns_pct",
        }


# --- edge cases: legacy DB topics and unknown free text -------------------------


async def test_qa_legacy_membership_business_and_unknown(session) -> None:
    from app.api.v1.analytics import content_mix

    ch = PublishingChannel(code="qa_legacy", chat_id="@qa_legacy", language="ru")
    session.add(ch)
    await session.commit()
    await session.refresh(ch)
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    items = []
    for i, topic in enumerate(["membership", "business", "unknown_free_text"]):
        it = ContentItem(external_url=f"https://example.com/qa-leg-{i}",
                         title=f"leg {i}", body_text="x", topic=topic, language="ru")
        session.add(it)
        items.append(it)
    await session.commit()
    for it in items:
        await session.refresh(it)
    session.add_all([
        ContentPublication(content_item_id=items[0].id, channel_id=ch.id,
                           mode="auto", status="published", published_at=now),
        ContentPublication(content_item_id=items[1].id, channel_id=ch.id,
                           mode="auto", status="published", published_at=now),
        ContentPublication(content_item_id=items[2].id, channel_id=ch.id,
                           mode="auto", status="published", published_at=now),
    ])
    await session.commit()
    res = await content_mix(session=session, principal=None, language=None, days=0)
    by_cat = {r["category"]: r["count"] for r in res["items"]}
    assert by_cat["travel_advantage"] == 1  # legacy membership
    assert by_cat["partnership"] == 1       # legacy business
    assert by_cat["uncategorized"] == 1     # unknown free text
    assert res["total"] == 3


# --- edge case: status=published with published_at NULL -------------------------


async def test_qa_published_null_timestamp(session) -> None:
    """If a 'published' row ever carries NULL published_at (not reachable via
    the delivery loop, which always stamps it — documented behavior): with
    days>0 it is excluded from the window; with days=0 (all time) it counts."""
    from app.api.v1.analytics import content_mix

    ch = PublishingChannel(code="qa_null_ts", chat_id="@qa_null", language="ru")
    session.add(ch)
    await session.commit()
    await session.refresh(ch)
    item = ContentItem(external_url="https://example.com/qa-null", title="null ts",
                       body_text="x", topic="stories", language="ru")
    session.add(item)
    await session.commit()
    await session.refresh(item)
    session.add(ContentPublication(content_item_id=item.id, channel_id=ch.id,
                                   mode="auto", status="published", published_at=None))
    await session.commit()
    res30 = await content_mix(session=session, principal=None, language=None, days=30)
    assert res30["total"] == 0
    res_all = await content_mix(session=session, principal=None, language=None, days=0)
    assert res_all["total"] == 1


# --- (j) compliance: UI-facing labels carry no income promises ------------------


def test_qa_labels_no_income_promises() -> None:
    for row in CHANNEL_CONTENT_TARGETS:
        for key in ("label_ru", "label_en"):
            text = str(row[key]).lower().replace("ё", "е")
            assert "доход" not in text
            assert "заработ" not in text
            assert "income" not in text
            assert "пассивн" not in text
            assert "passive" not in text
            assert "гаранти" not in text
            assert "guarantee" not in text
