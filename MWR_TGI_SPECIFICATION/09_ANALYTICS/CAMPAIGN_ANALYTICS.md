# CAMPAIGN_ANALYTICS.md

Статус: **Approved** (MVP-009/MVP-010: Performance Feedback + расходы по валютам) · Источник: ТЗ §4.11-9 (Performance Feedback), §4.14 (Marketing KPI) · Реализация: `GET /analytics/campaigns`
Связанные: ATTRIBUTION_MODEL.md, TRAFFIC_SOURCES.md, D-015, D-013

## 1. Метрики на share link (D-015)

- `touches` — касания по `touch_events.share_link_id` (источник: deep links бота).
- `leads` — лиды, у которых `user_id` входит в пользователи касаний ссылки.
- `registered_users` — из них с фактом `registration_confirmed`.
- `cost_by_currency` / `cpc_by_currency` / `cpl_by_currency` — **реализовано (MVP-010)**: append-only факты `campaign_expenses` (share_link_id, amount Numeric(12,2), currency ISO-3, expense_date, note); D-013 interim — исходная валюта хранится as-is, агрегация ГРУППИРУЕТ по валютам без пересчёта; CPC/CPL считаются по валюте при touches/leads > 0, иначе null. Финальная валюта отчётности и конверсия по курсам — решение владельца (D-013 остаётся Open).
- Статус ссылки (`is_active`) и атрибуция (source/campaign/referrer_type) — для сопоставления эффективности.

## 2. Ограничения

- Attribution-цепочка «касание → пользователь» работает для касаний из бота (touch events фиксируются при /start с кодом); касания без Telegram-пользователя не дают leads.
- Расходы append-only: исправления — новая запись с note (маркировка корректировки); конверсия валют по курсам — после финального решения D-013.
