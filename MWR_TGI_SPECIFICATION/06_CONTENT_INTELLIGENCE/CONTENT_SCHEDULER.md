# CONTENT_SCHEDULER.md

Статус: **Approved** (MVP-008/011: очередь approved-публикаций + scheduled ingestion; MVP-016: окна доставки по каналам) · Источник: ТЗ §4.11 (Auto Publishing по расписанию) · Реализация: bot-поллер `process_pending_publications` (каждые 15с доставляет `approved`), `app/services/content.py::request_publication`
Связанные: AUTO_PUBLISHING.md, CONTENT_SOURCES.md, TELEGRAM_INTEGRATION.md

## 1. Реализовано (MVP-008/011)

- Очередь: публикации в статусе `approved` доставляются bot-поллером в Telegram-каналы (published/failed, published_message_id).
- **Scheduled ingestion (MVP-011)**: bot-процесс раз в `ingest_interval_seconds` (Settings, по умолчанию 0 = выключено) запускает RSS-ingestion активных источников (`run_ingestion_scheduler`, per-source error tolerance). Включается настройкой в .env.
- **Окна доставки по каналам (MVP-016)**: `publishing_channels.publish_from/publish_to` (TIME, UTC, миграция 0015; оба поля вместе или NULL/NULL = круглосуточно; from < to). Bot-цикл доставляет `approved` только внутри окна канала; вне окна публикация остаётся `approved` (без смены статуса) и уходит при открытии окна. UI — /scheduler («Контент» → «Планировщик публикаций», content:manage; PATCH /content/channels/{id}).

## 2. Будущие задачи

- Часовые пояса каналов (сейчас единый UTC), лимиты в день, Celery Beat для сложных расписаний.
- Retries failed-доставок с backoff (сейчас retry вручную: failed → approved).
- Пагинация/дедупликация лент по расписанию (авто-ingestion по расписанию).

## 3. Инварианты

- Доставка НЕ меняет комплаенс-статусы: только `approved` доставляется; blocked/rejected не доставляются никогда.
- Row-level блокировка (skip_locked) допускает N инстансов бота.
