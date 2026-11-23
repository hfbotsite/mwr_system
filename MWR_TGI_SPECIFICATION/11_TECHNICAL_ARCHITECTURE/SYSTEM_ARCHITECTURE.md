# SYSTEM_ARCHITECTURE

Статус: Draft — на утверждение владельцу · Версия: 0.1 · Источник: ТЗ §5, §6
Связанные: DATABASE_DESIGN.md, `../12_SECURITY_AND_QA/*`, `07_AI_ENGINE/AI_ARCHITECTURE.md`

## 1. Архитектурные принципы

1. **Модульный монолит + фоновые workers**, не микросервисы: единое backend-приложение, логически изолированные бизнес-модули, единая БД с чёткими границами сущностей, отдельные процессы фоновых задач, отдельные интеграционные адаптеры. При росте нагрузки компоненты выносятся в самостоятельные сервисы.
2. **Все внешние сервисы — через адаптеры**: замена AI-провайдера не требует переработки CRM или Telegram-бота.
3. **Разделение данных**: личные данные пользователя / CRM-профиль / события маркетинговой аналитики — отдельные области хранения (упрощает доступ, согласия, удаление данных).
4. **Серверные проверки**: права (RBAC) и авторизация Mini App (подпись initData) проверяются только на сервере.
5. **Append-only история**: изменение статусов не удаляет историю (корректирующие записи).

## 2. Логическая схема (ТЗ §5.2)

```
┌──────────────────────────────────────────────────────────────┐
│  Presentation Layer: Web Admin · Telegram Bot · Mini App     │
└──────────────────────────────┬───────────────────────────────┘
┌──────────────────────────────┴───────────────────────────────┐
│  API & Application Layer: Auth · Users · Business Logic · API│
└──────────────────────────────┬───────────────────────────────┘
┌─────────────────┬────────────┴──────────┬───────────────────┐
│ Business Modules│    AI Modules         │ Content Modules   │
│ CRM · Funnels · │ Intent · Content ·    │ Monitoring ·      │
│ Team · Campaigns│ Translation · Analytics│ Media · Publishing│
├─────────────────┴───────────────────────┼───────────────────┤
│           Compliance: Rules · Rights · Approval Gates       │
└──────────────────────────────┬───────────────────────────────┘
┌──────────────────────────────┴───────────────────────────────┐
│  Data & Infrastructure: PostgreSQL+PostGIS · Redis · S3 ·    │
│  Audit Log                                                   │
└──────────────────────────────────────────────────────────────┘
```

## 3. Технологический стек (ТЗ §5.1)

| Слой | Технология | Назначение |
|---|---|---|
| Backend | Python + FastAPI | основная бизнес-логика |
| Telegram | aiogram 3 | Router Bot и взаимодействие с Telegram |
| Frontend | Next.js + React + TypeScript | Web Admin и Mini App |
| UI | Tailwind CSS + shadcn/ui | интерфейс |
| Database | PostgreSQL | основные данные |
| Geo | PostGIS | географические данные |
| Cache/Queues | Redis | кэш и очереди |
| Background jobs | Celery | фоновые задачи |
| Scheduler | Celery Beat / отдельный планировщик | расписание публикаций |
| Parsing | Playwright | разрешённый мониторинг публичных источников |
| Charts | Apache ECharts | аналитика |
| Maps | MapLibre GL | геоаналитика |
| Media storage | S3-compatible | изображения и видео |
| AI | OpenAI API или совместимый провайдер | AI-функции (через адаптер) |
| OCR | PaddleOCR или облачный OCR | извлечение текста |
| Transcription | Whisper или облачный сервис | распознавание речи |
| Deployment | Docker Compose | развёртывание |

## 4. Карта модулей

| Модуль | Ответственность | Спецификация |
|---|---|---|
| Identity & Access | пользователи, роли, права, сессии | `05_CRM_AND_TEAM/ROLES_AND_PERMISSIONS.md`, `12_SECURITY_AND_QA/ACCESS_CONTROL.md` |
| CRM | единая запись, лиды, взаимодействия, согласия | `05_CRM_AND_TEAM/CRM_SPECIFICATION.md` |
| Funnels | Customer (10) / Partner (9) стадии и история | `05_CRM_AND_TEAM/CUSTOMER_FUNNEL.md`, `PARTNER_FUNNEL.md` |
| Team | иерархия доступа, распределение лидов | `05_CRM_AND_TEAM/TEAM_HIERARCHY.md`, `LEAD_DISTRIBUTION.md` |
| Registration | ручная верификация, 7 статусов, append-only | `05_CRM_AND_TEAM/REGISTRATION_VERIFICATION.md` |
| Telegram | Router Bot, каналы RU/EN, deep links, уведомления | `04_TELEGRAM/*` |
| Mini App | интерфейс пользователя, initData-авторизация | `03_USER_EXPERIENCE/MINI_APP_UX.md`, `MINI_APP_FUNCTIONS.md` |
| Marketing | источники, кампании, страны, атрибуция | `02_MARKETING/*` |
| Content Intelligence | конвейер контента, 3 режима публикации | `06_CONTENT_INTELLIGENCE/*` |
| AI Engine | 8 логических агентов (ролей) на Orchestration Layer | `07_AI_ENGINE/*` |
| Compliance | правила, права, гейты публикаций | `10_COMPLIANCE/*` |
| Analytics | KPI, воронки, кампании, команда, retention | `09_ANALYTICS/*` |
| Web Admin | 20 разделов панели | `08_WEB_ADMIN/*` |
| Operations | уведомления, задачи, jobs, errors | `04_TELEGRAM/NOTIFICATIONS.md` |

## 5. Ключевые процессы

### 5.1 Регистрация пользователя и ручная верификация
Bot/Mini App создаёт единую запись (Telegram user_id, язык, страна, источник) → сценарий регистрации выдаёт персональную реферальную ссылку MWR Life → ответственный менеджер вручную проводит статусы: `Not Started → Link Sent → Awaiting Confirmation → Registration Confirmed → Active Membership Confirmed` (+ `Rejected`, `Needs Review`). В карточке фиксируются: факт и дата отправки ссылки, факт и дата регистрации, подтверждение активного членства, комментарий-основание, кто и когда изменил статус. История не удаляется. AI и бот **не** подтверждают регистрацию/оплату.

### 5.2 Гибридное распределение лидов
Central Leads из общих кампаний → централизованный пул → распределение вручную или по конфигурируемым правилам (язык, страна, доступность партнёра, загрузка менеджера, направление интереса). Personal Leads закреплены за партнёром и не переназначаются автоматически. У каждого Central Lead есть ответственный.

### 5.3 Контентный конвейер (ТЗ §4.11)
1. Source Monitoring → 2. Content Extraction → 3. AI Classification → 4. Fact Verification → 5. Rights & Compliance → 6. Multilingual Adaptation (RU/EN без изменения фактических условий) → 7. Content Generation (заголовок, текст, CTA) → 8. Auto Publishing (публикация по расписанию; режим публикации — атрибут материала) → 9. Performance Feedback.

Режимы публикации: **Auto Publish** (разрешённые материалы, проверенные шаблоны) · **Conditional Publish** (с дополнительными условиями) · **Manual Review** (неизвестные права, финансовые заявления, брендовые материалы, спорные случаи). При `MWR Approval = Unknown` автопубликация материалов, требующих согласования, запрещена. Приписка Independent Distributor + логотип — обязательный гейт.

### 5.4 AI-функции (ТЗ §4.12)
Логические роли на общем **AI Orchestration Layer** (не 8 автономных сервисов): Intent Agent, Qualification Agent, Content Agent, Translation Agent, Fact-check Agent, Compliance Agent, Analytics Agent, Team Growth Agent. Каждый AI-ответ журналируется: входные данные, результат, модель, время, уверенность, результат проверки, причина блокировки. Запреты — см. AGENTS.md и `07_AI_ENGINE/AI_GUARDRAILS.md`.

## 6. Данные (ТЗ §5.3 — логическая модель)

| Группа | Сущности |
|---|---|
| Identity | Users, Telegram Accounts, Roles, Permissions |
| Geography | Countries, Languages, Market Status |
| Marketing | Sources, Campaigns, Ad Groups, Creatives |
| Audience | Interests, Intents, User Events |
| CRM | Leads, Customers, Partners, Interactions |
| Team | Teams, Team Memberships, Assignments |
| Funnels | Funnel Definitions, Funnel Stages, Stage History |
| Registration | Referral Links, Verification Records, Membership Status |
| Content | Sources, Content Items, Media Assets, Translations |
| AI | AI Tasks, AI Results, Classification Records |
| Compliance | Rules, Approvals, Rights Records, Violations |
| Publishing | Channels, Schedules, Publication Records |
| Analytics | Events, Aggregations, KPI Snapshots |
| Security | Audit Logs, Consents, Access Records |
| Operations | Notifications, Tasks, Jobs, Errors |

**Критические связи:** несколько интересов у одного пользователя; одновременный статус клиент+партнёр; лид → конкретный партнёр; партнёр → команда; менеджер → несколько партнёров; материал → несколько языковых версий; материал → несколько кампаний; пользователь → разные воронки; статус регистрации → история ручных подтверждений.

Детализация таблиц/индексов/ограничений — `DATABASE_DESIGN.md` и `ERD.md`.

## 7. API-группы (ТЗ §5.4)

`/auth` · `/users` · `/countries` · `/campaigns` · `/intents` · `/leads` · `/customers` · `/partners` · `/teams` · `/assignments` · `/funnels` · `/registrations` · `/content` · `/media` · `/translations` · `/publishing` · `/compliance` · `/analytics` · `/reports` · `/notifications` · `/consents`

Группа `/consents` добавлена к списку ТЗ §5.4 для фиксации и отзыва согласий (приёмочный сценарий ТЗ §7.2-16); состав и размещение — `API_SPECIFICATION.md`.

Каждый endpoint документируется: назначение, метод и URL, параметры, схема запроса, схема ответа, ошибки, права доступа, rate limits, требования к логированию → `API_SPECIFICATION.md`.

## 8. Внешние интеграции (ТЗ §5.5)

| Интеграция | Назначение | Статус |
|---|---|---|
| Telegram Bot API | бот, каналы, уведомления | необходимо |
| Telegram Mini Apps | пользовательский интерфейс | необходимо |
| OpenAI API (или совместимый) | AI-обработка | предпочтительно |
| S3 Storage | медиа | необходимо |
| Карты | геоаналитика | необходимо |
| Рекламные платформы | данные кампаний | по доступности API |
| MWR Life | проверка регистрации | пока ручной процесс |
| MWR Life Content | источники материалов | только разрешённые источники |

Реестр интеграций (владелец, статус, ограничения, доступы, условия, резервный сценарий) — `INTEGRATIONS.md`.

## 9. Нефункциональные требования (ТЗ §6)

| Категория | Требование |
|---|---|
| Производительность | p95 ≤ 500 мс для простых операций без внешних API |
| Доступность | 99,5% в месяц (ориентир MVP) |
| Масштабируемость | рост числа пользователей без изменения бизнес-логики |
| Безопасность | RBAC, защищённые сессии, контроль API |
| Надёжность | повтор фоновых задач при временных ошибках |
| Согласованность | защита от дублирования событий и повторной регистрации |
| Локализация | полная RU/EN |
| Аудит | история важных действий |
| Резервирование | автоматические ежедневные бэкапы + документированное восстановление |
| Мониторинг | CPU, RAM, DB, очереди, ошибки, доступность |

Значения — предварительные цели, подтверждаются нагрузочным профилем и бюджетом.

## 10. Инфраструктура MVP (ТЗ §6.1)

Один VPS 4 vCPU / 8 GB RAM · PostgreSQL + PostGIS · Redis · Docker Compose · S3-совместимое хранилище · резервное хранилище · внешний AI API. Бюджет на старте ≈ €45–85/мес (ориентир, пересчитывается после выбора провайдеров).

## 11. Порядок реализации (ТЗ §11)

1. Единая модель пользователя и идентификации → 2. CRM и командная структура → 3. Customer и Partner Funnels → 4. Telegram Router Bot → 5. Intent Detection → 6. Mini App → 7. Web Admin → 8. Content Intelligence → 9. Автоматическая публикация → 10. Аналитика и AI Growth Engine.

Модули могут делаться параллельно после утверждения общих интерфейсов и моделей данных. Mini App не первый (сначала модель пользователя/CRM), но входит в MVP. Детали — `../13_PROJECT_MANAGEMENT/IMPLEMENTATION_ROADMAP.md`.
