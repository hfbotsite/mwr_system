# NOTIFICATIONS.md

Статус: **Approved** (MVP-004/011) · Источник: ТЗ §4.5 (персональные уведомления) · Реализация: `notifications` outbox + bot-поллер (5с, batch 20), `POST /notifications/send` + `GET /users/{id}/notifications`
Связанные: ROUTER_BOT_SPEC.md, TELEGRAM_INTEGRATION.md, CRM consultations

## 1. Механика (MVP-004)

- `POST /notifications/send` (notifications:send + ensure_user_access) → строка `pending` → bot-поллер доставляет в Telegram → `sent` (message_id) / `failed` (error ≤255).
- Пользователь без Telegram-аккаунта → failed «user has no telegram account».
- skip_locked — безопасно при N инстансах (PG).

## 2. Отложено

- Retry failed — реализовано (MVP-012): `POST /notifications/{id}/retry` (failed → pending, бот доставляет повторно; скоуп ensure_user_access). Батч-шаблоны, push-кампании, preferences per user — отложено.
