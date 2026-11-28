# CONTENT_SCHEDULER.md

Статус: **Partial** (MVP-008: планирование = очередь approved-публикаций; тайминг — будущая задача) · Источник: ТЗ §4.11 (Auto Publishing по расписанию) · Реализация: bot-поллер `process_pending_publications` (каждые 15с доставляет `approved`), `app/services/content.py::request_publication`
Связанные: AUTO_PUBLISHING.md, CONTENT_SOURCES.md, TELEGRAM_INTEGRATION.md

## 1. Реализовано (MVP-008)

- Очередь: публикации в статусе `approved` доставляются bot-поллером в Telegram-каналы (published/failed, published_message_id).
- Приоритизация/окна публикации (расписание по каналам и языкам) — будущая задача (Celery Beat).

## 2. Будущие задачи

- Расписание публикации (окна, часовые пояса каналов, лимиты в день).
- Retries failed-доставок с backoff (сейчас failed терминален; повтор — новая публикация).
- Пагинация/дедупликация лент по расписанию (авто-ingestion по расписанию).

## 3. Инварианты

- Доставка НЕ меняет комплаенс-статусы: только `approved` доставляется; blocked/rejected не доставляются никогда.
- Row-level блокировка (skip_locked) допускает N инстансов бота.
