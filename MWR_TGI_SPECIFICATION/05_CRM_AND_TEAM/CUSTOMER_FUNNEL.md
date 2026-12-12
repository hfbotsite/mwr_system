# CUSTOMER_FUNNEL.md

> **Статус:** **Approved** (MVP-003, реализовано и покрыто тестами)
> **Источник:** ТЗ §4.6 · BUSINESS_REQUIREMENTS §2 · D-010 (открытый вопрос)
> **Реализация:** `backend/app/api/v1/funnels.py` (MVP-002: история стадий), `backend/app/api/v1/registrations.py` (MVP-003: сводка дат), `backend/app/models/seed.py` (справочник стадий)
> **Связанные:** REGISTRATION_VERIFICATION.md, PARTNER_FUNNEL.md, LEAD_MANAGEMENT.md

## 1. Стадии клиентской воронки (ТЗ §4.6; v2 — D-074)

Канонические коды стадий (`funnel_type = "customer"`; справочник `funnel_stages`, сид `app.models.seed.FUNNEL_STAGES`):

| № | Код | Название (RU) | Название (EN) |
|---|---|---|---|
| 1 | `visitor` | Посетитель | Visitor |
| 2 | `subscriber` | Подписчик канала | Channel Subscriber |
| 3 | `travel_interested` | Интерес к путешествиям | Travel Interested |
| 4 | `membership_interested` | Интерес к членству | Membership Interested |
| 5 | `registration_pending` | Регистрация ожидает | Registration Pending |
| 6 | `registered` | Зарегистрирован | Registered |
| 7 | `retained_customer` | Удержанный клиент | Retained Customer |
| 8 | `mwr_ambassador` | Амбассадор MWR | MWR Ambassador |

**Изменение состава (D-074, решение владельца 12.12.2026):** стадии `engaged` (Вовлечён), `qualified_customer` (Квалифицированный клиент) и `active_customer` (Активный клиент) удалены из справочника; `subscriber` переименован («Подписчик канала»); финальная стадия после `retained_customer` — `mwr_ambassador` (Амбассадор MWR). Выбранные ранее записи истории со старыми кодами сохраняются как факты (append-only), но новые записи с этими кодами невозможны (валидация по справочнику). Отображение текущей стадии, в коде которой больше нет строки справочника, — «стадия не задана» (D-072).

История стадий — append-only (`user_funnel_stage_history`): переходы пишутся вручную ответственным (`POST /users/{id}/funnel/customer/stages`), чтение — `GET /users/{id}/funnel/customer` по скоупу. Триггеры автоматической квалификации — открытый вопрос **D-010**: до его решения все стадии выставляются менеджером по результату коммуникации.

## 2. Отслеживаемые даты (ТЗ §4.6) и где каждая хранится

| Дата | Хранилище | Сущность (MVP) |
|---|---|---|
| Первый контакт | первая запись истории любой воронки пользователя (`entered_at`) | funnel history, MVP-002 |
| Запрос условий | первая запись `membership_interested` (`entered_at`) | funnel history, MVP-002 |
| Консультация | первая запись `consultations` (`consultation_date`, по умолчанию — момент создания) | consultations, MVP-003 |
| Отправка реферальной ссылки | первая верификация `link_sent` (`created_at`) | verification records, MVP-003 |
| Регистрация | первая верификация `registration_confirmed` (`created_at`) | verification records, MVP-003 |
| Подтверждение активности | первая верификация `active_membership_confirmed` (`created_at`) | verification records, MVP-003 |
| Последняя проверка статуса | `created_at` последней записи верификации | verification records, MVP-003 |
| Причины потери клиента | `note` записей верификации `rejected` | verification records, MVP-003 |

Сводка по одному пользователю собирается эндпоинтом `GET /api/v1/users/{user_id}/registration` (`{current_status, status_changed_at, dates, loss_reasons}`; детали — REGISTRATION_VERIFICATION.md §6).

## 3. Регистрация ≠ активный клиент

**Правило (ТЗ §4.6, BUSINESS_REQUIREMENTS §2):** система не считает регистрацию активным клиентом до ручного подтверждения статуса. Стадия `registered` выставляется только при верификации `registration_confirmed`; с D-074 стадия `active_customer` удалена — верификация `active_membership_confirmed` факт и дату активности фиксирует, стадию не меняет (маппинг — REGISTRATION_VERIFICATION.md §2). Подтверждение выполняется вручную owner / team_manager / sales_manager в пределах скоупа (инвариант 8 AGENTS.md).

## 4. Маппинг статусов верификации на стадии

Источник истины для маппинга — Verification Records (BUSINESS_REQUIREMENTS §2):

| Статус верификации | Стадия воронки |
|---|---|
| `not_started` | до Registration Pending |
| `link_sent` / `awaiting_confirmation` | Registration Pending |
| `registration_confirmed` | Registered |
| `active_membership_confirmed` | Active Customer |
| `rejected` / `needs_review` | вне воронки |

## 5. Доступ к данным воронки

Матрица «роль × permission» — ROLES_AND_PERMISSIONS.md (RBAC v3): запись стадий — `funnel:write`, чтение — `funnel:read` со скоупом `ensure_user_access`; чтение статусов/дат — `registrations:read` (у partner — только «свои пользователи»; analyst — осознанное PII-ограничение). Все проверки — серверные.

## 6. Открытые вопросы / не реализовано

- **D-010 (Open):** точный набор наблюдаемых триггеров квалификации по каждой стадии — стадии пишутся вручную.
- Автоматическое приведение стадии в соответствие статусу верификации (сейчас маппинг — правило для менеджера, стадию выставляет ответственный отдельной записью) — будущая задача.
- Метрики конверсии/удержания по воронке (`retained_customer`) — аналитика, будущая задача.
