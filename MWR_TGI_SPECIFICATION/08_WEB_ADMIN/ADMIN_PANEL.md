# ADMIN_PANEL.md

Статус: **Approved** (MVP-007) · Источник: ТЗ §4.13 · Реализация: `frontend/admin/` (Next.js + TypeScript + Tailwind + shadcn/ui)
Доступ: Web Admin = Bearer-сессии сотрудников (POST /auth/login, email+password); права — по матрице ROLES_AND_PERMISSIONS.md (RBAC v5), серверная проверка на каждом API-вызове.

## 1. Меню из 20 разделов (ТЗ §4.13) и статус

| № | Раздел | Статус | Примечание |
|---|---|---|---|
| 1 | Dashboard | **Implemented (MVP-007)** | GET /admin/stats; см. DASHBOARD.md |
| 2 | Audience | **Implemented (MVP-011)** | сегментация: страны/языки/намерения/статусы регистрации/достижение стадий (агрегаты, analytics:read) |
| 3 | Leads CRM | **Implemented (MVP-007)** | список лидов (Personal/Central), создание, назначение ответственного |
| 4 | Customers | **Implemented (MVP-007, частично)** | карточка пользователя через Users → full (профиль, воронка, верификация, согласия); отдельный список «только клиенты» — с воронкой стадий (MVP-008+) |
| 5 | Partners | Reserved | отдельный partners-реестр с onboarding-шагами (MVP-008+) |
| 6 | Team Management | **Implemented (MVP-007)** | команды, состав, наставники |
| 7 | Customer Funnel | **Implemented (MVP-007)** | история стадий + добавление (append-only) |
| 8 | Partner Funnel | **Implemented (MVP-007)** | история стадий + добавление (append-only) |
| 9 | Geo Analytics | Implemented | Карта мира MapLibre (MVP-015): хороплет, hover, поп-ап со списком пользователей |
| 10 | Traffic Sources | **Implemented (MVP-007, частично)** | Share Links (создание/список/отзыв, D-015); реестр источников/касаний — расширяется с кампаниями |
| 11 | Campaigns | **Implemented (MVP-008/010/011)** | группировка по кампаниям, креативы/группы ссылок, расходы (D-013), Performance Feedback; API рекламных платформ — по доступности |
| 12 | Content Intelligence | **Implemented (MVP-008, ядро)** | источники (пустой реестр, D-009), ingestion, материалы+классификация, публикации (3 режима+гейты); Media Library и Performance Feedback — минимально/отложено |
| 13 | Content Studio | **Implemented (MVP-008, частично)** | ручная композиция материалов + переводы RU/EN; полноценный редактор — MVP-009+ |
| 14 | Планировщик публикаций (/scheduler) | Implemented | Окна доставки по каналам, UTC (MVP-016); календарь с органайзером задач (D-033) |
| 15 | Translations | Reserved | переводы RU/EN (MVP-008+) |
| 16 | Compliance | **Implemented (MVP-011)** | медиа-права, заблокированные публикации с причинами, AI-журнал (агрегат) |
| 17 | AI Analytics | **Implemented (MVP-011)**; страница осталась по прямому URL, но убрана из сайдбара — дублирует журнал «AI-генерация» (решение владельца 02.12.2026) | агрегат по задачам/моделям/review (analytics:read); детальный журнал — owner-only (input_text = ПД) |
| 18 | Reports | **Implemented (MVP-009)** | Overview/Funnels/Campaigns/Team/Retention — facts-only JSON-отчёты (REPORTING.md); экспорт CSV/PDF — отложено |
| 19 | Users & Roles | **Implemented (MVP-007)** | список/поиск/пагинация, карточка, назначение/снятие ролей (owner, roles:assign); группы по ролям, управление группами и системными ролями (D-032); статус аккаунта (D-030) |
| 20 | Settings | **Implemented (MVP-007, частично)** | Countries-справочник (статусы D-004); остальные настройки — по мере модулей |

## 2. Реализованные разделы — источники данных

- **Dashboard**: `GET /api/v1/admin/stats` (scope global/team; DASHBOARD.md).
- **Leads CRM**: `GET /leads` (?type=) → `POST /leads` → `POST /leads/{id}/assign`; правила: personal требует ответственного (422), assign — только Central, assignee — partner/sales_manager/owner (D-072; ТЗ §4.8).
- **Users & Roles**: `GET /users` (search/limit/offset) → `GET /users/{id}/full` (профиль, telegram-аккаунты, роли, намерения, сводка регистрации ТЗ §4.6, согласия); `POST|DELETE /users/{id}/roles` (owner, roles:assign; guard «нельзя снять свою owner-роль»).
- **Team Management**: `GET /teams` → `POST /teams` → `POST /teams/{id}/members` (manager/partner); наставники — `POST /users/{id}/mentor`.
- **Funnels**: выбор пользователя → `GET /users/{id}/funnel/{type}` (история) + `POST .../stages` (append-only, предупреждение в UI); верификация — `GET|POST /users/{id}/registration[/status]` (7 статусов ТЗ §4.9, referral_link при link_sent).
- **Countries**: `GET|POST|PATCH /countries` (статусы Research…Disabled, D-004).
- **Links**: `GET|POST /links` → `PATCH /links/{id}` (только is_active).

## 3. Скоупы в интерфейсе

Интерфейс отражает серверные скоупы (ROLES_AND_PERMISSIONS.md §4): team_manager видит только пользователей/лиды/команды своей команды (D-018 interim); partner/sales_manager интерфейс Web Admin не открывают (разделы для них — Telegram/Mini App); analyst — Reserved-разделы будущей аналитики. Скрытие пунктов меню — удобство, а не механизм защиты (инвариант 9: серверная проверка).

## 4. Аутентификация

- `POST /auth/login` (email+password) → Bearer-сессия (общий механизм sessions, TTL 7 дней).
- Токен сессии хранится в **sessionStorage** браузера (MVP-015, D-029: переживает F5 — memory-only разлогинивал на каждом обновлении; умирает с закрытием браузера; Mini App сохраняет строгий memory-only). Permissions хранятся рядом и используются ТОЛЬКО для UI-гейтов — реальные права всегда серверные (require_permission). При 401 — редирект на login.
- CSP/HSTS — в next.config (по образцу miniapp); перед деплоем — CSP-nonce (DECISION_LOG тех.п.15).
