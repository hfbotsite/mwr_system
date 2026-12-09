"""Router-bot handler-level tests (MVP-004a): global errors handler.

These tests import aiogram (unlike the Telegram-free service tests) and
cover the registration of the global errors handler on the dispatcher
and its reply behaviour: localized text for a resolvable user, English
fallback otherwise, and never raising out of the error path itself.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

from aiogram.types import Chat, ErrorEvent, Message, Update
from aiogram.types import User as TgUser

from app.bot import handlers
from app.bot.__main__ import build_dispatcher
from app.bot.handlers import error_reply_text, on_unexpected_error
from app.bot.texts import text


def _error_event(telegram_user_id: int = 777) -> ErrorEvent:
    return ErrorEvent(
        update=Update(
            update_id=1,
            message=Message(
                message_id=1,
                date=datetime.now(timezone.utc),
                chat=Chat(id=telegram_user_id, type="private"),
                from_user=TgUser(
                    id=telegram_user_id, is_bot=False, first_name="Ann"
                ),
                text="/broken",
            ),
        ),
        exception=RuntimeError("boom"),
    )


def test_global_error_handler_is_registered() -> None:
    """The dispatcher carries the bot router with the errors handler."""
    dispatcher = build_dispatcher()
    registered = [
        handler.callback
        for sub_router in dispatcher.sub_routers
        for handler in sub_router.errors.handlers
    ]
    assert on_unexpected_error in registered


def test_error_reply_text_localized() -> None:
    assert error_reply_text("ru") == text("ru", "error")
    assert error_reply_text("en") == text("en", "error")
    assert error_reply_text("de") == text("en", "error")  # en fallback


async def test_error_handler_replies_in_user_locale(
    monkeypatch,
) -> None:
    """Resolved user → reply with the localized error text."""
    sent: list[str] = []

    async def fake_answer(self, text_body: str, **kwargs):
        sent.append(text_body)

    async def fake_resolve(telegram_user_id: int):
        return SimpleNamespace(locale="ru")

    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve)
    monkeypatch.setattr(Message, "answer", fake_answer)

    handled = await on_unexpected_error(_error_event())
    assert handled is True
    assert sent == [text("ru", "error")]


async def test_error_handler_english_when_user_unresolved(monkeypatch) -> None:
    """No resolvable user (or resolver failure) → English text, no raise."""

    async def fake_resolve_none(telegram_user_id: int):
        return None

    sent: list[str] = []

    async def fake_answer(self, text_body: str, **kwargs):
        sent.append(text_body)

    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve_none)
    monkeypatch.setattr(Message, "answer", fake_answer)
    handled = await on_unexpected_error(_error_event())
    assert handled is True
    assert sent == [text("en", "error")]

    async def fake_resolve_boom(telegram_user_id: int):
        raise RuntimeError("db is down")

    sent.clear()
    monkeypatch.setattr(handlers, "_resolve_bot_user", fake_resolve_boom)
    handled = await on_unexpected_error(_error_event())
    assert handled is True
    assert sent == [text("en", "error")]  # failure logged only, reply still sent


async def test_bot_waits_for_the_network_before_polling(monkeypatch) -> None:
    """09.12.2026: after a PC reboot the network comes up later than the
    containers — the bot must wait for Telegram, not lose its polling."""
    import app.bot.__main__ as bot_main
    from aiogram.exceptions import TelegramNetworkError

    calls: list[int] = []
    sleeps: list[float] = []

    class FakeBot:
        async def get_me(self):
            calls.append(1)
            if len(calls) < 3:
                raise TelegramNetworkError(method=object(), message="network is down")
            return object()

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(bot_main.asyncio, "sleep", fake_sleep)
    await bot_main.wait_for_telegram(FakeBot())
    assert len(calls) == 3 and sleeps == [5, 5]
