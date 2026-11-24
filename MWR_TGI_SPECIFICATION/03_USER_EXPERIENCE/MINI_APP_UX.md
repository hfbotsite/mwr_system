# MINI_APP_UX.md

> **Статус:** **Approved** (MVP-006 — реализовано, покрыто тестами)
> **Источник:** ТЗ §4.10 (Telegram Mini App), §7.2 (приёмочные сценарии)
> **Реализация:** `frontend/miniapp/` (Next.js + React + TypeScript + Tailwind, стек по AGENTS.md), backend: `app/api/v1/miniapp.py`, `app/services/miniapp.py`, миграция `0010_consents`
> **Связанные:** MINI_APP_FUNCTIONS.md, PRIVACY_AND_CONSENT.md, ROUTER_BOT_SPEC.md (меню бота), INTENT_DETECTION.md, BRAND_USAGE_RULES.md

## 1. Обзор

Telegram Mini App — второй канал платформы (первый — Router Bot). Платформа —
самостоятельный бренд **World Travel Insider** (инвариант 1, D-002a);
упоминания сторонних компаний в интерфейсе отсутствуют до появления
«Approved Company References» (см. §9).

Аутентификация: `Telegram.WebApp.initData` проверяется **только на сервере**
(подпись HMAC + свежесть `auth_date`, AGENTS.md — клиентским данным доверять
нельзя) и обменивается на обычную bearer-сессию: `POST /api/v1/miniapp/auth`.

## 2. Разделы (10, ТЗ §4.10)

Навигация: нижняя панель (Home · Travel · Interests · FAQ · Settings) + сетка
разделов на Home; все 10 разделов достижимы не более чем за два перехода.

| # | Раздел (маршрут) | Содержимое |
|---|---|---|
| 1 | **Home** (`/`) | Приветствие по имени, сводка: текущие намерения, краткий статус регистрации |
| 2 | **Travel** (`/travel`) | Нейтральный travel-контент-заглушка («материалы готовятся») |
| 3 | **Travel Advantage** (`/travel-advantage`) | Заглушка «материалы готовятся» — БЕЗ упоминания компаний |
| 4 | **Membership** (`/membership`) | Заглушка «материалы готовятся» — БЕЗ упоминания компаний |
| 5 | **Income Opportunity** (`/income`) | Заглушка «материалы готовятся» — без обещаний дохода (инвариант 4) |
| 6 | **Business** (`/business`) | Заглушка «материалы готовятся» |
| 7 | **FAQ** (`/faq`) | Статический RU/EN список 7 нейтральных вопросов-ответов |
| 8 | **Request Consultation** (`/consultation`) | Форма: свободное описание запроса → `POST /me/consultations` + подтверждение |
| 9 | **My Interests** (`/interests`) | 5 намерений с отметкой текущих; выбор → `POST /me/intents` (`source=mini_app`); снятие — отложено |
| 10 | **Language & Country** (`/settings`) | Смена языка RU/EN (`PATCH /me`); выбор страны из списка `approved_for_promotion` (`GET /me/countries` → `PATCH /me`); блок «Приватность»: текущие согласия + переключатели |

Кнопки «Связаться» на заглушках ведут в раздел Request Consultation;
персональная ссылка регистрации выдаётся ботом (MVP-003/004) — в Mini App
показывается только статус регистрации (`GET /me/registration`).

## 3. Auth-flow и dev-режим

1. При старте берётся `Telegram.WebApp.initData` → `POST /api/v1/miniapp/auth` →
   `{access_token, expires_at, user}`; токен хранится **только в памяти**
   (memory-only, без `localStorage` — минимизация последствий компрометации
   через XSS, ревью MVP-006a); при каждой загрузке приложения initData
   обменивается заново; все запросы `/me/*` идут с `Authorization: Bearer`.
2. Без Telegram (dev/тест): если `initData` отсутствует и задана переменная
   `NEXT_PUBLIC_DEV_INITDATA` (готовая строка initData для тестового бота) —
   используется она. **В прод-сборке флаг не выставляется** — прод-сборка с
   выставленным флагом падает на этапе build (guard в `next.config.ts`).
3. Если ни initData, ни dev-строки нет — экран «Откройте через Telegram».

API base URL: `NEXT_PUBLIC_API_BASE_URL` (по умолчанию `http://localhost:8001`).

## 4. Согласия (первый вход)

При первом входе (нет ни одной записи `consents`) показывается диалог с двумя
согласиями (`marketing_messages`, `data_processing`), чекбоксы по умолчанию
**выключены**; выбор сохраняется через `POST /me/consents` (append-only,
отзыв работает — PRIVACY_AND_CONSENT.md, сценарий ТЗ §7.2-16). Управление
согласиями — в разделе Language & Country.

## 5. Локализация (RU + EN обязательны)

Простой плоский словарь `src/lib/i18n/{ru,en}.ts`; язык берётся из профиля
(`users.locale`, fallback `ru`); смена языка — `PATCH /me` и мгновенная
перерисовка. Все видимые строки — через словарь.

## 6. Стилистика

Тёмная тема — **зафиксирована** (`dark` в layout, `WebApp.colorScheme` не
учитывается); брендинг — «World Travel Insider» текстом; логотипы
сторонних компаний не используются; favicon — нейтральный (инвариант 3);
никаких обещаний пассивного дохода (инвариант 4).

Упрощение MVP: атрибут `lang="ru"` в layout задан жёстко (не переключается
при смене языка) — контент полностью локализуется через словарь
`src/lib/i18n/{ru,en}.ts`, сам атрибут `html lang` остаётся `ru`.

## 7. API Mini App (backend)

| Запрос | Назначение |
|---|---|
| `POST /miniapp/auth` | initData → bearer-сессия (503 если бот-токен не настроен) |
| `GET /me/profile` | Профиль + намерения + согласия + сводка регистрации |
| `PATCH /me` | Язык / страна (валидация по справочнику D-004: не `disabled`) |
| `GET/POST /me/intents` | Текущие намерения / self-declaration (`source='mini_app'`) |
| `GET /me/registration` | Сводка MVP-003 |
| `POST /me/consultations` | Запрос консультации + подтверждение (outbox) |
| `GET/POST /me/consents` | Текущие согласия / append-only запись (отзыв всегда доступен) |
| `GET /me/countries` | Страны `approved_for_promotion` для выбора |

Маршруты `/me/*` — principal-based self-service без новых permissions
(матрица v4 не меняется): пользователь действует только от своего имени,
чужой `user_id` → 403; сервисный principal (бот) обязан указать `user_id`
явно, иначе 422. Персональная ссылка регистрации и подтверждение
регистрации/членства в Mini App НЕ выдаются (инвариант 8).

## 8. Dev/сборка

`cd frontend/miniapp && npm install && npm run build` (type-check) ·
`npm run start` — прод-сервер Next.js. Компоненты UI — shadcn-совместимые
локальные компоненты (`src/components/ui/`, см. README раздела).

## 9. Compliance-заметки

* Разделы Travel Advantage / Membership / Income Opportunity / Business —
  нейтральные заглушки «материалы готовятся»; **компании не упоминаются** до
  появления «Approved Company References» (инвариант 3).
* Приписка «INDEPENDENT DISTRIBUTOR» появляется **только вместе с
  соответствующим логотипом** при публикации реальных материалов
  (инвариант 2) — в MVP-006 материалов нет, приписки нет.
* Тексты без бизнес-обещаний, в т.ч. без обещаний пассивного дохода
  (инвариант 4).
* Согласия: только факт-записи append-only; отзыв работает всегда
  (ТЗ §7.2-16); текущее состояние — последняя запись по типу.
