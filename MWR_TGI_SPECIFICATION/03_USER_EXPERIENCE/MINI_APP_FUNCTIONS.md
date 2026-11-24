# MINI_APP_FUNCTIONS.md

> **Статус:** **Approved** (MVP-006 — реализовано; отложенные функции помечены)
> **Источник:** ТЗ §4.10 (функции Mini App), §7.2 (приёмочные сценарии)
> **Реализация:** `frontend/miniapp/` + backend `app/api/v1/miniapp.py`, `app/services/{miniapp,consents,intents,registration}.py`
> **Связанные:** MINI_APP_UX.md (разделы и UX), PRIVACY_AND_CONSENT.md (согласия), INTENT_DETECTION.md (источники намерений), REGISTRATION_VERIFICATION.md (регистрация), ROUTER_BOT_SPEC.md

## 1. Функции ТЗ §4.10 → где реализовано

| Функция ТЗ | Реализация (MVP-006) |
|---|---|
| **Аутентификация через initData** | `POST /api/v1/miniapp/auth`: серверная проверка подписи (HMAC-SHA256, `WebAppData`), TTL `auth_date` (`MINIAPP_INITDATA_TTL_SECONDS`, default 86400) → bearer-сессия (существующий механизм `sessions`). Пустой `BOT_TOKEN` → 503 (функция выключена) |
| **Мультиязычность (RU/EN)** | `users.locale` из Telegram `language_code` при первом входе; смена — `PATCH /me` (`locale: 'ru'|'en'`); интерфейс — плоский словарь `src/lib/i18n/{ru,en}.ts`, язык из профиля, fallback `ru` |
| **Синхронизация профиля** | Один человек — одна запись: Mini App находит того же пользователя по `telegram_user_id` (переиспользована логика бота, без дублей); страна/язык меняются в любом канале и видны в обоих (`PATCH /me`, `GET /me/profile`) |
| **Интересы (намерения)** | Список 5 намерений (`GET /intents` — публичный справочник) + текущие (`GET /me/intents`); выбор намерения (снятие — отложено, см. §2) — `POST /me/intents` с `source='mini_app'` (self-declaration, INTENT_DETECTION.md §2; upsert текущего состояния) |
| **Запрос консультации** | `POST /me/consultations` — append-only запись `consultations` + pending-подтверждение в outbox (доставит бот) — тот же контракт, что у кнопки «Консультация» в боте |
| **Согласия (включая отзыв)** | Модель `consents` (append-only, миграция 0010): `GET /me/consents` — текущее состояние по типам; `POST /me/consents` — grant/revocate; **отзыв работает всегда** (сценарий ТЗ §7.2-16). Первый вход — диалог согласий. Staff-чтение истории — `GET /users/{id}/consents` (`funnel:read` + скоуп) |
| **Статус регистрации / переход к регистрации** | `GET /me/registration` — сводка MVP-003 (текущий статус + даты). Персональная ссылка регистрации выдаётся **ботом** в рамках сценария регистрации; подтверждение регистрации/членства — только вручную в CRM (инвариант 8). В Mini App — статус + кнопка «Связаться» (консультация) |
| **История действий** | Через append-only факт-записи: `consultations` (запросы консультаций), `user_intents` (текущие намерения + журнал предложений в `ai_results`), `consents` (полная история согласий с источником). Staff видит через существующие CRM-эндпоинты |
| **Выбор страны** | `GET /me/countries` (только `approved_for_promotion`, D-004) → `PATCH /me` (валидация: справочник + не `disabled`). Замечание: staff-список `GET /countries` требует `countries:read`, которого у пользователей платформы нет — поэтому сделан principal-based self-service вариант без изменения матрицы |
| **Travel-контент** | Раздел Travel — нейтральная заглушка; реальные материалы — после compliance-гейта (MEDIA_RIGHTS.md, PUBLICATION_GATES.md) |

## 2. Отложено (не входит в MVP-006)

* Реальные материалы разделов Travel Advantage / Membership / Income
  Opportunity / Business — по мере прохождения гейтов (компании не
  упоминаются до «Approved Company References»).
* Персональная ссылка регистрации внутри Mini App (сейчас — только через
  бота) и карточка «история действий» для пользователя (сейчас — факт-записи
  в БД + staff-эндпоинты).
* `user_events` (аналитика просмотров разделов) — отдельная задача
  аналитики; атрибуция касаний сейчас остаётся на touch_events бота (D-015).
* Webhook / прод-деплой Mini App URL (`MINI_APP_URL` — кнопка в меню бота
  уже поддержана, MVP-004), Guest Pass (D-003 — не в MVP).

## 3. Инварианты, проверенные в MVP-006

* initData проверяется **только на сервере** (подпись + свежесть); клиентские
  данные не доверенные (AGENTS.md).
* Матрица прав не менялась (v4: 16 permissions / 47 grants): `/me/*` —
  principal-based self-service; пользователь действует только от своего имени
  (чужой `user_id` → 403), сервисный principal обязан указать `user_id` (422).
* RU + EN обязательны; тексты — без бизнес-обещаний; логотипы компаний не
  используются; приписка INDEPENDENT DISTRIBUTOR появится только вместе с
  логотипом при публикации реальных материалов.
