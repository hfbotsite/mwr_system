# ROLES_AND_PERMISSIONS.md

> **Статус:** **Approved** (MVP-007, реализовано и покрыто тестами; матрица — RBAC v7; история v1→v2 — MVP-002, v2→v3 — MVP-003, v3→v4 — MVP-004, v4→v5 — MVP-007, v5→v6 — MVP-008, v6→v7 — MVP-009)
> **Источник:** ТЗ §4.8, §5 · BUSINESS_REQUIREMENTS §5 · решения владельца D-015/D-015a/D-016/D-017/D-004
> **Реализация:** `backend/app/core/auth.py` (Principal + require_permission), `backend/app/services/access.py` (скоупы), `backend/app/models/seed.py` (сид матрицы), `backend/app/api/v1/links.py` (скоуп share links)
> **Связанные:** TEAM_HIERARCHY.md, LEAD_MANAGEMENT.md, REGISTRATION_VERIFICATION.md, ROUTER_BOT_SPEC.md, DEEP_LINKS.md, `../11_TECHNICAL_ARCHITECTURE/DATABASE_DESIGN.md`

## 1. Принципы

1. Права проверяются **на серверной стороне** (инвариант 9 AGENTS.md): скрытие элемента интерфейса никогда не является механизмом разграничения доступа. Каждый API-эндпоинт объявляет требуемый permission явно (`require_permission(...)`), а область данных (скоуп) проверяется отдельно в логике эндпоинта.
2. Матрица «роль × permission» хранится в БД (таблицы `roles`, `permissions`, `role_permissions`) и пересчитывается идемпотентным сидом при каждой миграции: лишние пары удаляются, недостающие добавляются (reconcile). Ручные гранты вне матрицы не сохраняются.
   - **С 01.12.2026 (D-032) владелец управляет ролями через Web Admin:** создаёт группы и системные роли с правами, меняет набор прав ролей и удаляет роли, не назначённые пользователям (`POST /roles`, `PATCH /roles/{code}`, `DELETE /roles/{code}` — право `roles:assign`); имена ролей API тоже принимает, но в UI редактор меняет только права. Код остаётся источником начального состояния матрицы, текущий набор прав ролей меняется в UI.
   - **Роль `owner` защищена:** не удаляется и не теряет ни одного имеющегося права (409) — она гарантирует, что матрицу можно восстановить через API.
   - Внимание: сид-сверка при миграциях по-прежнему приводит `role_permissions` к матрице кода — изменения прав из UI действуют до следующей такой миграции (тех.п.20 DECISION_LOG).
   - **Задачи органайзера (D-034, 02.12.2026)**: поручать задачи — `content:manage` (owner, контент-менеджер: любому пользователю и роли) и `teams:manage` (руководитель команды: только участникам своих команд); любой пользователь — поручить себе. Исполнитель может отметить «выполнено»; видимость списка — по исполнителям/авторству (см. CONTENT_SCHEDULER.md).
3. Два вида principals (MVP-001b):
   - **Пользователь** — Bearer-сессия (`Authorization: Bearer`), права = объединение permissions его ролей;
   - **Сервис** (`X-Internal-Key`: бот, фоновые workers) — доверенный principal с полным доступом; сознательное задокументированное решение MVP-001b. Записи, созданные сервисом, маркируются `NULL` в полях актора (`leads.created_by`, `user_funnel_stage_history.changed_by`, `registration_verifications.changed_by`, `consultations.created_by`, `mentor_assignments.assigned_by`), а `teams.owner_user_id` для сервисных созданий берётся из тела запроса или остаётся `NULL`.
4. Permission решает, доступен ли эндпоинт вообще (иначе **403**). Скоуп решает, к каким строкам данных применим вызов: чужие данные — **403** («Access to this user's CRM data is denied»), несуществующие объекты — **404**.

## 2. Permissions (21)

| Permission | Значение |
|---|---|
| `roles:read` | просмотр справочника ролей |
| `roles:assign` | назначение и снятие ролей пользователей (`POST|DELETE /users/{id}/roles`; owner; MVP-007); управление ролями — создание (в том числе системных), изменение имён и прав, удаление (`POST /roles`, `PATCH /roles/{code}`, `DELETE /roles/{code}`; owner; D-032) |
| `users:read` | просмотр профилей пользователей (Web Admin: список/карточка — со скоупом D-018 interim, MVP-007) |
| `users:write` | создание/изменение пользователей (MVP-002: создание); статус аккаунта `active`/`blocked`/`archived` — `PATCH /users/{id}/status` (D-030, owner) |
| `teams:read` | просмотр команд (с учётом скоупа); история наставников (`GET /users/{id}/mentors`) |
| `teams:manage` | создание команд, управление составом; назначение наставника (`POST /users/{id}/mentor`) |
| `leads:read` | просмотр лидов (с учётом скоупа) |
| `leads:create` | создание лидов (Personal/Central) |
| `leads:assign` | назначение ответственного на Central-лид |
| `leads:delete` | удаление записи лида (D-071) |
| `funnel:read` | справочник стадий воронок; истории/консультации конкретного пользователя — по скоупу |
| `funnel:write` | добавление записей в append-only историю стадий; фиксация консультаций (по скоупу) |
| `registrations:read` | чтение статуса верификации, истории верификаций и сводки дат пользователя (по скоупу; MVP-003) |
| `registrations:verify` | верификация: добавление записей статуса регистрации (по скоупу; MVP-003) |
| `links:manage` | share links (D-015): создание `POST /links`, просмотр `GET /links` (со скоупом), отзыв `PATCH /links/{id}` (MVP-004) |
| `countries:read` | просмотр справочника стран (география D-004; MVP-004) |
| `countries:manage` | управление справочником стран: создание и ручные статусы владельца (MVP-004) |
| `notifications:send` | постановка уведомлений в outbox и просмотр истории отправок (по скоупу; MVP-004) |
| `content:read` | просмотр источников/материалов/публикаций Content Intelligence (MVP-008) |
| `content:manage` | управление конвейером: источники, ingestion, классификация, переводы, медиа-права (MVP-008) |
| `content:publish` | публикация материалов: 3 режима, approve/reject (MVP-008) |
| `analytics:read` | агрегированная аналитика (overview/funnel/campaigns/team/retention/audience; owner/TM/analyst — RBAC v7; MVP-009) |

Расширение матрицы новыми разделами (контент, аналитика и т.д.) — через новые permissions и запись в DECISION_LOG.

## 3. Матрица «роль × permission» (RBAC v7)

| | owner | team_manager | partner | sales_manager | content_manager | analyst | viewer |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| `roles:read` | ✔ | ✔ | | | ✔ | | ✔ |
| `roles:assign` | ✔ | | | | | | |
| `users:read` | ✔ | ✔ | | | | | |
| `users:write` | ✔ | | | | | | |
| `teams:read` | ✔ | ✔ | ✔ | | | ✔ | ✔ |
| `teams:manage` | ✔ | ✔ | | | | | |
| `leads:read` | ✔ | ✔ | ✔ | ✔ | | | |
| `leads:create` | ✔ | ✔ | | | | | |
| `leads:assign` | ✔ | ✔ | | | | | |
| `leads:delete` | ✔ | ✔ | | | | | |
| `funnel:read` | ✔ | ✔ | ✔ | ✔ | | ✔ | |
| `funnel:write` | ✔ | ✔ | ✔ | ✔ | | | |
| `registrations:read` | ✔ | ✔ | ✔ | ✔ | | | |
| `registrations:verify` | ✔ | ✔ | | ✔ | | | |
| `links:manage` | ✔ | ✔ | ✔ | ✔ | | | |
| `countries:read` | ✔ | ✔ | | | | | |
| `countries:manage` | ✔ | | | | | | |
| `notifications:send` | ✔ | ✔ | | | | | |
| `content:read` | ✔ | | | | | | |
| `content:manage` | ✔ | | | | ✔ | | |
| `content:publish` | ✔ | | | | ✔ | | |
| `analytics:read` | ✔ | ✔ | | | | ✔ | |

Число грантов по ролям (проверяется тестом): owner = 21, team_manager = 15, partner = 6, sales_manager = 6, analyst = 3, viewer = 2, content_manager = 4 (всего 57 пар, 21 permissions).

Примечания:
- `content_manager` (MVP-008): `content:read/manage/publish` — Content Intelligence и публикации; публикации в каналы — режимы Auto/Conditional/Manual Review (ТЗ §4.11); `content_manager` НЕ верифицирует регистрации и не управляет командами.
- **MVP-009:** `analytics:read` у owner/team_manager/analyst — эндпоинты /analytics/* (overview/funnel/campaigns/team/retention/audience). owner и analyst — глобальные агрегаты; team_manager — в скоупе своих команд. Агрегаты без ПД-деталей (см. §6).
- `viewer` — только «разрешённые данные» (ТЗ §4.8): справочники ролей и команд.
- У partner нет `leads:create`: в MVP-002 лиды создают владелец проекта / руководители команд / сервисные интеграции (бот, будущие задачи). Партнёрский «личный шеринг» обычных пользователей попадает в Central-пул (D-015a) — источник лидов, не ручная операция партнёра.
- **MVP-003:** у partner `registrations:read` без `registrations:verify` — партнёр видит статус верификации своих пользователей, но не подтверждает регистрацию/членство (инвариант 8 AGENTS.md: подтверждение — только вручную ответственным сотрудником). `sales_manager` получает verify по скоупу «назначенные ему лиды» (ТЗ §4.8 «Sales Manager — назначенные лиды»).
- **MVP-004:** `links:manage` у partner/sales_manager — самостоятельная генерация тегированных ссылок (D-015); у partner `countries:read`/`countries:manage` нет (география — управленческий справочник), `notifications:send` только у owner/team_manager (персональные рассылки — не партнёрская операция).

## 4. Правила скоупов (какие строки данных видит роль)

Скоупы реализованы в `app/services/access.py` (`visible_team_ids`, `ensure_user_access`, `lead_scope_conditions`, `can_manage_team_members`, `can_read_team`) и применяются эндпоинтами teams/leads/funnels/registrations.

| Роль | Команды (`GET /teams`) | Лиды (`GET /leads`) | Share links (`GET /links`, MVP-004) | Данные пользователя (истории воронок, верификация, консультации, наставники, уведомления — ensure_user_access) |
|---|---|---|---|---|
| owner (проекта) | все | все | все | любые |
| team_manager | команды, где он владелец (`teams.owner_user_id`) или участник с `team_role='manager'` | лиды пользователей его команд + лиды, назначенные членам его команд | все | члены его команд; пользователи, чьи лиды назначены членам его команд |
| partner | команды, где он состоит участником | только лиды с `assigned_user_id == self` | только созданные им (`created_by == self`) | пользователи, у которых есть лид, назначенный ему |
| sales_manager | — | лиды, назначенные ему | только созданные им (`created_by == self`) | пользователи, у которых есть лид, назначенный ему |
| analyst | — | нет доступа (403 по permission) | нет доступа (403 по permission) | **нет** — осознанное PII-ограничение, см. §6 |
| viewer / content_manager | по membership (как правило — пусто) | нет доступа (403 по permission) | нет доступа (403 по permission) | нет |

Дополнительно:
- `POST /teams/{id}/members` — только владелец команды (`teams.owner_user_id`) или владелец проекта (роль owner).
- `POST /leads/{id}/assign` — только Central-лиды (Personal → 422, ТЗ §4.8 «не переназначаются»); team_manager назначает **только членам своих команд** (иначе 422), owner — любому подходящему по роли.
- Назначаемый ответственный (assignee) обязан иметь роль `partner` или `sales_manager` (иначе 422).
- `POST /users/{id}/mentor` (MVP-003) — `teams:manage` + скоуп; назначаемый (`user_id`) обязан иметь роль `partner` (иначе 422), наставник — существующий пользователь, не совпадающий с назначаемым (иначе 422).
- Верификация регистрации (`POST /users/{id}/registration/status`, MVP-003) — `registrations:verify` + скоуп; чтение (`GET /users/{id}/registration[/history]`) — `registrations:read` + скоуп (partner — только чтение «своих пользователей»).
- Личные данные пользователя (истории воронок, верификация, консультации) закрыты скоупом для **всех** ролей, включая чтение: ни у одной роли нет «анонимного» доступа к чужому профилю + стадиям.
- Share links (MVP-004): `PATCH /links/{id}` — partner/sales_manager только свою ссылку (чужая → 403); поля кампании неизменяемы, меняется только `is_active`. Создание partner-ссылки требует `referrer_user_id` с ролью partner (иначе 422).
- Страны (MVP-004): справочник без построчного скоупа — чтение по `countries:read` (owner/TM), управление по `countries:manage` (owner, ручные статусы D-004).
- Уведомления (MVP-004): `POST /notifications/send` и `GET /users/{id}/notifications` — `notifications:send` + `ensure_user_access` (team_manager — только пользователям своих команд).
- Профили в Web Admin (MVP-007, **D-018 interim-правило**): `GET /users` (список с поиском/пагинацией), `GET /users/{id}` и `GET /users/{id}/full` (карточка: профиль, роли, намерения, сводка регистрации, согласия) — owner видит всех, **team_manager — только пользователей своих команд** (privacy-консервативный дефолт; финальное решение владельца по D-018 — открытый вопрос). Прочие роли `users:read` не имеют (403).
- Управление ролями (MVP-007): `POST /users/{id}/roles` и `DELETE /users/{id}/roles/{role_code}` — `roles:assign` (только owner). Защита: нельзя снять роль `owner` у самого себя (422, предотвращает lockout); дубль назначения → 409; неизвестный код роли → 422 (assign) / 404 (revoke).

## 5. Серверный enforcement (как это работает)

1. `get_principal` резолвит principal: Bearer-сессия → валидная строка `sessions` + активный пользователь; иначе `X-Internal-Key` → ServicePrincipal.
2. `require_permission(code)` — dependency каждого эндпоинта: сервис пропускается, у пользователя проверяется наличие permission (403 при отсутствии). Неавторизованный запрос — 401.
3. Скоуп-проверки выполняются в теле эндпоинта поверх permission-проверки; списочные эндпоинты фильтруют запросы к БД условиями скоупа (не пост-фильтрацией).
4. RBAC-данные пользователя (роли и permissions) загружаются вместе с сессией; изменение ролей администратором вступает в силу для новых запросов.

## 6. PII-ограничение для analyst (осознанное решение MVP-002)

`analyst` имеет `funnel:read`, но справочник стадий (`GET /funnels/{type}/stages`) — единственное, что ему доступно. Чтение истории стадий конкретного пользователя (`GET /users/{id}/funnel/{type}`) содержит персональные данные и закрыто `ensure_user_access` для analyst/viewer/content_manager → 403. С MVP-003 то же распространяется на статусы верификации и сводку дат (`registrations:read`/`registrations:verify` у analyst отсутствуют — 403 по permission). Агрегированная аналитика по командам/воронкам (без ПД) — отдельная будущая задача; до её реализации доступ аналитика к индивидуальным данным запрещён. Это соответствует ТЗ §4.8 («Analyst — разрешённая аналитика») и BUSINESS_REQUIREMENTS §5 («Аналитика команды учитывает границы доступа к персональным данным»).

## 7. Соответствие инвариантам и приёмка

- Инвариант 8 (AGENTS.md): подтверждение регистрации/членства — только вручную в CRM; реализовано в MVP-003 как append-only записи верификации со статусами `registration_confirmed` / `active_membership_confirmed` (REGISTRATION_VERIFICATION.md).
- Инвариант 9: RBAC на сервере (см. §1).
- Матрица и скоупы покрыты тестами: `backend/tests/test_seed_reconcile.py` (reconcile, счётчики грантов v7 — 57 пар / 21 permissions), `test_admin_api.py` (MVP-007), `test_analytics_api.py`, `test_admin_sections.py` (MVP-009/011), `test_content_pipeline.py`, `test_content_api.py` (MVP-008), `test_crm_teams.py`, `test_crm_leads.py`, `test_crm_funnels.py`, `test_registrations.py`, `test_consultations.py`, `test_mentors.py`, `test_countries_api.py`, `test_links_api.py`, `test_notifications_api.py`, `test_bot_services.py` (401/403/404/409/422-сценарии по каждой роли).

## 8. Открытые вопросы (не реализовано намеренно)

- Авто-правила распределения Central-лидов (D-010-смежное) — LEAD_DISTRIBUTION.md, будущая задача; в MVP-002 распределение ручное.
- Триггеры автоматической квалификации стадий (D-010, Open) — стадии пишутся вручную ответственным.
- Критерий Active Partner (D-011, Open) — переход Registered Partner → Active Partner только ручной отметкой.
- ~~Управление ролями пользователей через API~~ — реализовано в MVP-007 (`roles:assign`, owner-only; см. §4).
- Контроль onboarding / история обучения партнёра — отдельная сущность onboarding-шагов, вне MVP-003 (PARTNER_FUNNEL.md §3).
- Управление share links через Web Admin UI (редактирование кампаний, статистика ссылок) и ретраи failed-уведомлений — будущие задачи (MVP-004 даёт API-минимум: создание/список/отзыв; TELEGRAM_INTEGRATION.md §3).
