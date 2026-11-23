# ROUTER_BOT_SPEC.md

> **Статус:** **Approved** (MVP-004 — реализовано, покрыто тестами на уровне БД)
> **Источник:** ТЗ §4.5 (Router Bot), §4.3 (атрибуция) · решения владельца D-015/D-015a/D-004
> **Реализация:** `backend/app/bot/` (`__main__.py` — процесс, `handlers.py` — тонкие хэндлеры, `services.py` — бизнес-логика без Telegram, `texts.py` — RU/EN тексты), `backend/app/models/{marketing,operations,geo}.py`
> **Связанные:** DEEP_LINKS.md, CHANNELS_SPEC.md, TELEGRAM_INTEGRATION.md, NOTIFICATIONS.md, `../02_MARKETING/ATTRIBUTION_MODEL.md`, `../05_CRM_AND_TEAM/LEAD_MANAGEMENT.md`, `../05_CRM_AND_TEAM/ROLES_AND_PERMISSIONS.md` (матрица v4)

## 1. Роль бота

Единый **Router Bot** — единственная точка входа аудитории из Telegram: регистрация пользователя, определение языка и страны, приём deep-link-кодов атрибуции, маршрутизация лидов (D-015a) и доставка персональных уведомлений (outbox). Бот — **доверенный сервисный principal** (`X-Internal-Key` для API, полный доступ — решение MVP-001b); записи, созданные ботом, маркируются `NULL` в полях актора (`leads.created_by`, `consultations.created_by`).

Процесс: `python -m app.bot` (compose-сервис `bot`, профиль `bot`). Без `BOT_TOKEN` процесс логирует warning и завершается с кодом 0 (бот опционален в dev). Перед стартом api/bot накатить `alembic upgrade head` (общие models).

## 2. Поток /start

### 2.1 Идентификация (инвариант «один человек — одна запись»)

1. Бот ищет `telegram_accounts` по `telegram_user_id`.
2. Найдено → **контекст восстановлен** (повторный /start НЕ создаёт новую запись, НЕ повторяет регистрацию; AGENTS.md — восстановление контекста при возврате).
3. Не найдено → создаётся `users` (email/password NULL, `display_name` = first_name/username) + `telegram_accounts` (is_primary=True, username/имена/language_code из Telegram).

### 2.2 Язык

- Новый пользователь: язык = `language` из share link (если задан) → иначе Telegram `language_code` (`ru`/`ru-*` → `ru`, остальное → `en`).
- Существующий: язык не меняется /start'ом; меняется кнопкой «Сменить язык».

### 2.3 Deep-link payload (D-015)

`/start <code>` → поиск активной (`is_active=true`) строки `share_links` по `code`:

- **Найдена и активна** → создаётся `touch_events` (денормализованные поля source/campaign/creative/language/post + referrer_type/referrer_user_id + telegram_user_id + user_id + raw_payload) — **всегда**, и для нового, и для существующего пользователя (касание — факт).
- **Не найдена / неактивна** → пользователь обрабатывается как **direct** (без touch, без лида); бот НЕ выдаёт ошибку (устаревший/неверный код — не вина пользователя).

### 2.4 Лиды (D-015a, ТЗ §4.8) — только для НОВОГО пользователя

| Ссылка | Лид |
|---|---|
| `referrer_type='partner'` | **Personal**, `assigned_user_id` = referrer (ТЗ §4.8), `assigned_at` = момент |
| `referrer_type='user'` / `'system'` | **Central** (без ответственного), referrer сохраняется в touch event как факт (информационная атрибуция) |
| без ссылки (direct) | лид не создаётся |
| существующий пользователь + любая новая ссылка | лид НЕ создаётся (профилактика дублей), только touch event |

`leads.user_id` заполняется сразу (бот достоверно знает персону — сервисная запись; identity-resolution не требуется). Триггеры квалификации стадий НЕ выполняются (D-010 открыт; Intent Engine — MVP-005).

### 2.5 Выбор страны (D-004)

- Новый пользователь: страна неизвестна → `need_country_selection=True` → бот показывает клавиатуру стран (все страны справочника, кроме `promotion_status='disabled'`).
- Выбор: `set_country(session, user_id, code)` — валидация кода в справочнике + `promotion_status != 'disabled'`, иначе отказ (бот-аналог 422: сообщение «страна недоступна»/«не распознана»).
- Повторный /start пользователя без страны снова предлагает выбор.

## 3. Главное меню (ReplyKeyboard)

| Кнопка (RU / EN) | Поведение (MVP-004) |
|---|---|
| «Путешествия» / «Travel» | заглушка: «информационные материалы появятся позже» (нейтрально, без обещаний) |
| «Членство» / «Membership» | заглушка (аналогично) |
| «Доход» / «Income» | заглушка (аналогично) |
| «Консультация» / «Consultation» | создаёт запись `consultations` (`summary='requested via bot'`, append-only) + pending-уведомление пользователю «ваш запрос принят» (доставит outbox) |
| «Мой статус» / «My status» | переиспользует сводку MVP-003 (`build_registration_summary`): страна, статус регистрации |
| «Сменить язык» / «Language» | переключение ru ↔ en, обновление `users.locale`, перерисовка меню |
| «Сменить страну» / «Country» | клавиатура стран → `set_country` (правила D-004) |
| Mini App (url-кнопка) | показывается только при заданном `MINI_APP_URL`; пусто → кнопка скрыта |

Кнопки обеих локалей принимаются всегда (после смены языка старый текст кнопки продолжает работать). Тексты — `app/bot/texts.py` (RU/EN обязательны по AGENTS.md).

**Compliance:** тексты-заглушки нейтральны, без бизнес-обещаний (инвариант 4); логотипы MWR Life / Travel Advantage в боте не используются; платформа — самостоятельный бренд World Travel Insider (инвариант 1).

## 4. Уведомления (outbox)

- API `POST /notifications/send` (`notifications:send`: owner/TM, скоуп `ensure_user_access`) создаёт строку `notifications` со статусом `pending`. API **не отправляет** сообщения сам.
- Бот-процесс каждые 5с забирает батч pending (до 20) → находит `telegram_user_id` пользователя → отправляет → `status='sent'`, `sent_at=now`; при ошибке отправки → `status='failed'`, `error` (≤255 симв.). Пользователь без Telegram-аккаунта → `failed` с `error='user has no telegram account'`.
- `failed` — терминальный статус (повторная доставка = новая запись); история: `GET /users/{id}/notifications` (`notifications:send` + скоуп).

## 5. Ограничения (осознанные, MVP-004)

- **Список читателей каналов и просмотры постов недоступны** (ограничение Bot API) — воронка строится на взаимодействиях в боте (touch events), см. TELEGRAM_INTEGRATION.md.
- Сценарии меню — только заглушки-ответы; квалификация стадий, Intent Engine — MVP-005 (D-010 открыт).
- Регистрация/членство бот НЕ подтверждает (инвариант 8 AGENTS.md) — только вручную в CRM (REGISTRATION_VERIFICATION.md).
- Webhook не используется (long polling в dev; webhook — при публичном URL, будущая задача).
- Guest Pass (D-003) — не входит в MVP.
- Страновая клавиатура — плоский список справочника (3 кнопки в ряд); пагинация/поиск — при необходимости в будущих задачах.
