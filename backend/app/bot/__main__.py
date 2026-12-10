"""Router bot process entry point: ``python -m app.bot``.

Behaviour (ROUTER_BOT_SPEC.md / TELEGRAM_INTEGRATION.md):

* ``BOT_TOKEN`` empty → a warning is logged and the process exits 0 (the
  bot is optional in dev; compose runs it under the ``bot`` profile).
* Otherwise: aiogram long polling (webhook requires a public URL — a
  future task) plus an outbox poller that delivers ``pending``
  notifications every 5 seconds and marks them sent/failed.
"""

import asyncio
import logging
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramNetworkError
from aiogram.fsm.storage.memory import MemoryStorage

from app.bot.channel_check import run_channel_subscription_checker
from app.bot.handlers import router as bot_router
from app.bot.survey_handlers import router as survey_router
from app.bot.services import process_pending_notifications
from app.core.config import get_settings
from app.core.db import get_session_factory
from app.services.content import (
    default_rss_fetcher,
    process_pending_publications,
    process_scheduled_ingestion,
)

logger = logging.getLogger("tgi.bot")

OUTBOX_POLL_INTERVAL_SECONDS = 5.0
OUTBOX_BATCH_SIZE = 20
PUBLICATION_POLL_INTERVAL_SECONDS = 15.0


async def run_ingestion_scheduler(session_factory) -> None:
    """Loop: scheduled RSS ingestion every ``ingest_interval_seconds`` (MVP-011).

    Interval 0 (default) → the scheduler never runs a cycle; ingestion stays
    manual via POST /content/pipeline/ingest (CONTENT_SCHEDULER.md)."""
    settings = get_settings()
    interval = float(settings.ingest_interval_seconds)
    if interval <= 0:
        logger.info("Ingestion scheduler disabled (ingest_interval_seconds=0)")
        return
    logger.info("Ingestion scheduler started (interval=%.1fs)", interval)
    while True:
        try:
            outcome = await process_scheduled_ingestion(
                session_factory, default_rss_fetcher
            )
            logger.info("Scheduled ingestion: %s", outcome)
        except Exception:  # noqa: BLE001 — the scheduler must survive DB hiccups
            logger.exception("Ingestion scheduler cycle failed")
        await asyncio.sleep(interval)


async def run_publication_poller(bot: Bot, interval: float = PUBLICATION_POLL_INTERVAL_SECONDS) -> None:
    """Loop: approved content publications → send to Telegram channels →
    mark published/failed (MVP-008, AUTO_PUBLISHING.md)."""
    session_factory = get_session_factory()
    logger.info(
        "Publication poller started (interval=%.1fs)", interval
    )
    while True:
        try:
            await process_pending_publications(bot, session_factory)
        except Exception:  # noqa: BLE001 — the poller must survive DB hiccups
            logger.exception("Publication poll cycle failed")
        await asyncio.sleep(interval)


async def _send_telegram_message(bot: Bot, telegram_user_id: int, message: str) -> None:
    await bot.send_message(chat_id=telegram_user_id, text=message)


async def run_outbox_poller(bot: Bot, interval: float = OUTBOX_POLL_INTERVAL_SECONDS) -> None:
    """Loop: pending notifications → send → mark sent/failed (every 5s)."""
    session_factory = get_session_factory()

    async def sender(telegram_user_id: int, message: str) -> None:
        await _send_telegram_message(bot, telegram_user_id, message)

    logger.info("Outbox poller started (interval=%.1fs)", interval)
    while True:
        try:
            await process_pending_notifications(
                session_factory, sender, batch_size=OUTBOX_BATCH_SIZE
            )
        except Exception:  # noqa: BLE001 — the poller must survive DB hiccups
            logger.exception("Outbox poll cycle failed")
        await asyncio.sleep(interval)


def build_dispatcher() -> Dispatcher:
    """Dispatcher with the bot router — includes the global errors handler
    registered on the router (unexpected exceptions are answered with the
    localized error text, handlers.py::on_unexpected_error)."""
    dispatcher = Dispatcher(storage=MemoryStorage())
    # D-066: the survey router is first — it takes the survey screens and
    # the two bottom buttons (language, country) in any state.
    dispatcher.include_router(survey_router)
    dispatcher.include_router(bot_router)
    return dispatcher


async def wait_for_telegram(bot: Bot) -> None:
    """Wait until Telegram answers. After a reboot of the owner's PC the
    containers start before the network is up: the first Telegram call
    used to fail, polling stopped silently and the process stayed alive on
    its background tasks (observed 08–09.12.2026). Every 5 seconds."""
    warned = False
    while True:
        try:
            await bot.get_me()
            return
        except TelegramNetworkError as exc:
            if not warned:
                logger.warning("Telegram is unreachable — waiting for the network: %s", exc)
                warned = True
            await asyncio.sleep(5)


async def main() -> int:
    settings = get_settings()
    if not settings.bot_token:
        logger.warning(
            "BOT_TOKEN is not configured — the router bot will not start. "
            "Set BOT_TOKEN in .env to enable Telegram polling (exit 0)."
        )
        return 0

    bot = Bot(token=settings.bot_token)
    await wait_for_telegram(bot)
    dispatcher = build_dispatcher()
    session_factory = get_session_factory()

    outbox_task = asyncio.create_task(run_outbox_poller(bot))
    publication_task = asyncio.create_task(run_publication_poller(bot))
    ingestion_task = asyncio.create_task(run_ingestion_scheduler(session_factory))
    # D-069: confirm the channel subscriptions through the bot's admin rights.
    channel_task = asyncio.create_task(
        run_channel_subscription_checker(bot, session_factory)
    )
    logger.info("Router bot started (long polling)")
    try:
        await dispatcher.start_polling(bot)
    finally:
        outbox_task.cancel()
        try:
            await outbox_task
        except asyncio.CancelledError:
            pass
        publication_task.cancel()
        try:
            await publication_task
        except asyncio.CancelledError:
            pass
        ingestion_task.cancel()
        try:
            await ingestion_task
        except asyncio.CancelledError:
            pass
        channel_task.cancel()
        try:
            await channel_task
        except asyncio.CancelledError:
            pass
        await bot.session.close()
    return 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    raise SystemExit(asyncio.run(main()))
