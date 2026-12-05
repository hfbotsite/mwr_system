"""Audience summary endpoint (D-035 Этап B): Channel Audience
(getChatMemberCount), Bot Users, Qualified Leads — analytics:read."""

from datetime import datetime, timezone

import httpx
from aiogram import Bot
from sqlalchemy import select

from conftest import make_user


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def test_audience_requires_analytics_read(client: httpx.AsyncClient) -> None:
    viewer = await make_user(client, "aud-viewer@example.com", role_codes=["viewer"])
    owner = await make_user(client, "aud-owner@example.com", role_codes=["owner"])
    assert (await client.get("/api/v1/analytics/acquisition")).status_code == 401
    assert (
        await client.get(
            "/api/v1/analytics/acquisition", headers=_bearer(viewer["token"])
        )
    ).status_code == 403
    assert (
        await client.get(
            "/api/v1/analytics/acquisition", headers=_bearer(owner["token"])
        )
    ).status_code == 200


async def test_audience_counts_bot_users_and_qualified_leads(
    client: httpx.AsyncClient, session, session_factory
) -> None:
    """Bot Users = distinct Telegram users; Qualified Leads = distinct users
    with a declared intent; subscribers are None without BOT_TOKEN."""
    from app.models.audience import Intent, UserIntent
    from app.models.content import PublishingChannel
    from app.models.identity import TelegramAccount, User

    owner = await make_user(client, "owner-audsum@example.com", role_codes=["owner"])

    users = []
    for tg in (930001, 930002):
        user = User(email=f"bot-{tg}@example.com", locale="ru", status="active")
        session.add(user)
        await session.flush()
        session.add(TelegramAccount(user_id=user.id, telegram_user_id=tg))
        users.append(user)
    intent = (
        await session.execute(select(Intent).where(Intent.code == "travel_user"))
    ).scalar_one()
    session.add(
        UserIntent(user_id=users[0].id, intent_id=intent.id, source="bot")
    )
    session.add(
        PublishingChannel(
            code="wti_travel",
            kind="telegram",
            chat_id="@wti_travel",
            language="ru",
            is_active=True,
        )
    )
    await session.commit()

    response = await client.get(
        "/api/v1/analytics/acquisition", headers=_bearer(owner["token"])
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["telegram_available"] is False
    assert body["telegram_error"]
    assert body["bot_users"] >= 2
    assert body["qualified_leads"] >= 1
    assert len(body["channels"]) >= 1
    assert all(c["subscribers"] is None for c in body["channels"])


async def test_audience_subscribers_via_mocked_telegram(
    client: httpx.AsyncClient, session, session_factory, monkeypatch
) -> None:
    """With BOT_TOKEN set, each active channel gets a live
    getChatMemberCount (mocked Telegram API)."""
    from app.core.config import get_settings
    from app.models.content import PublishingChannel

    session.add(
        PublishingChannel(
            code="wti_travel",
            kind="telegram",
            chat_id="@wti_travel",
            language="ru",
            is_active=True,
        )
    )
    await session.commit()

    owner = await make_user(client, "owner-audt@example.com", role_codes=["owner"])

    async def fake_count(self, chat_id):
        return 150

    monkeypatch.setattr(Bot, "get_chat_member_count", fake_count)
    monkeypatch.setattr(get_settings(), "bot_token", "7000000001:test-token")

    response = await client.get(
        "/api/v1/analytics/acquisition", headers=_bearer(owner["token"])
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["telegram_available"] is True
    channels = {c["code"]: c for c in body["channels"]}
    assert channels["wti_travel"]["subscribers"] == 150


async def test_audience_partial_telegram_failure_isolated(
    client: httpx.AsyncClient, session, session_factory, monkeypatch
) -> None:
    """One channel's Telegram failure → its subscribers None, the other
    still counted (QA gate D-035 Этап B P3-1, ported from the probe)."""
    from app.core.config import get_settings
    from app.models.content import PublishingChannel

    session.add(
        PublishingChannel(
            code="qa_bad",
            kind="telegram",
            chat_id="@qa_bad",
            language="ru",
            is_active=True,
        )
    )
    session.add(
        PublishingChannel(
            code="qa_ok",
            kind="telegram",
            chat_id="@qa_ok",
            language="ru",
            is_active=True,
        )
    )
    await session.commit()

    owner = await make_user(client, "owner-audf@example.com", role_codes=["owner"])

    async def fake_count(self, chat_id):
        if chat_id == "@qa_bad":
            raise RuntimeError("channel unavailable")
        return 777

    monkeypatch.setattr(Bot, "get_chat_member_count", fake_count)
    monkeypatch.setattr(get_settings(), "bot_token", "7000000001:test-token")

    response = await client.get(
        "/api/v1/analytics/acquisition", headers=_bearer(owner["token"])
    )
    assert response.status_code == 200, response.text
    channels = {c["code"]: c for c in response.json()["channels"]}
    assert channels["qa_bad"]["subscribers"] is None
    assert channels["qa_ok"]["subscribers"] == 777


async def test_audience_malformed_token_degrades_gracefully(
    client: httpx.AsyncClient, session, session_factory, monkeypatch
) -> None:
    """QA gate D-035 Этап B (P1): a malformed BOT_TOKEN must degrade to
    telegram_error + null subscribers — never a 500 (aiogram validates the
    token in Bot.__init__, before the try's except can bind `bot`)."""
    from app.core.config import get_settings
    from app.models.content import PublishingChannel

    session.add(
        PublishingChannel(
            code="wti_travel",
            kind="telegram",
            chat_id="@wti_travel",
            language="ru",
            is_active=True,
        )
    )
    await session.commit()

    owner = await make_user(client, "owner-malt@example.com", role_codes=["owner"])
    monkeypatch.setattr(get_settings(), "bot_token", "garbage-token")

    response = await client.get(
        "/api/v1/analytics/acquisition", headers=_bearer(owner["token"])
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["telegram_available"] is True
    assert body["telegram_error"]
    assert all(c["subscribers"] is None for c in body["channels"])


async def test_audience_telegram_wide_failure_sets_error(
    client: httpx.AsyncClient, session, session_factory, monkeypatch
) -> None:
    """A valid-format token but a Telegram-wide failure: every channel's
    count fails → telegram_error explains the «н/д»s."""
    from app.core.config import get_settings
    from app.models.content import PublishingChannel

    session.add(
        PublishingChannel(
            code="wti_travel",
            kind="telegram",
            chat_id="@wti_travel",
            language="ru",
            is_active=True,
        )
    )
    await session.commit()

    owner = await make_user(client, "owner-tgfail@example.com", role_codes=["owner"])

    async def fake_count(self, chat_id):
        raise RuntimeError("telegram unreachable")

    monkeypatch.setattr(Bot, "get_chat_member_count", fake_count)
    monkeypatch.setattr(get_settings(), "bot_token", "7000000001:test-token")

    response = await client.get(
        "/api/v1/analytics/acquisition", headers=_bearer(owner["token"])
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["telegram_available"] is True
    assert body["telegram_error"]
    assert all(c["subscribers"] is None for c in body["channels"])
