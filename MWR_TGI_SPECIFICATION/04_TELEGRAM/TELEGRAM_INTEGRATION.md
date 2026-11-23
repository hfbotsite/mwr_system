# TELEGRAM_INTEGRATION.md

> **Статус:** **Approved** (MVP-004 — интеграция Router Bot реализована; ограничения зафиксированы и учтены в архитектуре)
> **Источник:** ТЗ §4.5 · решение владельца (ограничения Bot API)
> **Реализация:** `backend/app/bot/` (aiogram 3, long polling + outbox poller), `backend/app/models/operations.py` (Notification)
> **Связанные:** ROUTER_BOT_SPEC.md, CHANNELS_SPEC.md, NOTIFICATIONS.md, DEEP_LINKS.md

## 1. Ограничения Bot API (принципиальные)

| Ограничение | Следствие для системы |
|---|---|
| **Нет достоверного списка читателей канала** | сегментация по читателям невозможна; аудитория строится из пользователей бота/Mini App |
| **Нет индивидуальных просмотров постов** | пост-метрики не фиксируются; воронка строится на **взаимодействиях в боте** (touch events от share links, нажатия кнопок), а не на статистике канала (SCOPE_AND_BOUNDARIES, «Ограничения Telegram») |
| Бот видит пользователя только после /start | touch/лид возможен только после первого контакта; трафик ведётся в бота через deep links |
| Лимит исходящего сообщения ~4096 символов | `notifications.text` — 4000 (валидация на API) |

## 2. Подключение

- Перед стартом api/bot накатить `alembic upgrade head` (общие models).
- **Long polling** (aiogram 3 `Dispatcher.start_polling`) — режим dev/staging: не требует публичного URL и TLS.
- **Webhook** — при публичном URL в проде; в MVP-004 не реализован (будущая задача; настройки webhookId/webhookSecret при появлении).
- Конфигурация: `BOT_TOKEN` (пусто → бот-процесс логирует warning и завершается с кодом 0), `BOT_USERNAME` (публичный юзернейм для сборки share-ссылок), `MINI_APP_URL` (url-кнопка меню; пусто → скрыта) — `.env.example`, compose-сервис `bot` (профиль `bot`).

## 3. Доставка уведомлений (outbox pattern)

API и бот только **записывают** `notifications` (status `pending`); доставка — в процессе бота:

1. Цикл каждые 5с: батч pending (≤20) по возрастанию id.
2. Для каждой строки резолвится `telegram_user_id` (первый `telegram_accounts` пользователя); нет аккаунта → `failed` (`error='user has no telegram account'`).
3. `bot.send_message` → успех: `status='sent'`, `sent_at`; исключение: `status='failed'`, `error` (строка ≤255, трuncation).
4. **Error handling**: сбой одной строки не влияет на остальные (commit построчно); сбой всего цикла логируется и цикл продолжается. `failed` — терминальный статус: повторная доставка = новая запись уведомления (не silently-drop).

Это осознанное MVP-решение: no retries/backoff — `failed` виден в истории (`GET /users/{id}/notifications`) и обрабатывается вручную; ретраи/экспоненциальный backoff — будущая задача (Operations).

## 4. Безопасность и compliance

- Бот — доверенный сервисный principal (`X-Internal-Key` к API; ACCESS_CONTROL.md MVP-001b). Токен бота — секрет (`BOT_TOKEN`), в коммиты не попадает (`.env` вне git).
- Данные пользователя: только переданные Telegram при /start (id, username, имена, language_code) — D-015/PRIVACY_AND_CONSENT; сбор профилей третьих лиц запрещён.
- Никаких рассылок без действия пользователя: уведомления создаются ответственными сотрудниками через API (или сервисом в ответ на запрос пользователя, например подтверждение консультации).
- AI-функции в боте отсутствуют (MVP-004): инварианты 7 AGENTS.md не затрагиваются.
