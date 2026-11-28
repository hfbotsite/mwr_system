# CAMPAIGN_ANALYTICS.md

Статус: **Approved** (MVP-009, Performance Feedback по ссылкам) · Источник: ТЗ §4.11-9 (Performance Feedback), §4.14 (Marketing KPI) · Реализация: `GET /analytics/campaigns`
Связанные: ATTRIBUTION_MODEL.md, TRAFFIC_SOURCES.md, D-015, D-013

## 1. Метрики на share link (D-015)

- `touches` — касания по `touch_events.share_link_id` (источник: deep links бота).
- `leads` — лиды, у которых `user_id` входит в пользователи касаний ссылки.
- `registered_users` — из них с фактом `registration_confirmed`.
- `cost` / `cpc` — **null**: расходы кампаний в MVP не хранятся (D-013: валюта/курсы — открытый вопрос). Появление сущности expenses — будущая задача.
- Статус ссылки (`is_active`) и атрибуция (source/campaign/referrer_type) — для сопоставления эффективности.

## 2. Ограничения

- Attribution-цепочка «касание → пользователь» работает для касаний из бота (touch events фиксируются при /start с кодом); касания без Telegram-пользователя не дают leads.
- CPC/CPL требуют расходов — после expenses-сущности и D-013.
