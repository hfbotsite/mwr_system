# DATABASE_DESIGN

Статус: Draft (логическая модель) · Источник: ТЗ §5.3 · Следующий шаг: `ERD.md` (точные таблицы, связи, индексы, ограничения)
Ревью #1: технические вопросы к ERD — DECISION_LOG, раздел «Технические вопросы к этапу ERD»

## 1. Принципы хранения

1. Единая PostgreSQL (+PostGIS) — CRM, аналитика и контентные данные на старте; отдельные аналитические СУБД не нужны (ТЗ §5.1).
2. **Обязательное архитектурное разделение** (ТЗ §5.3):
   - личные данные пользователя;
   - CRM-профиль пользователя;
   - события маркетинговой аналитики.
   Цель: управление доступом, хранение согласий и удаление данных без разрушения CRM-истории. Механика (отдельные схемы/домены, матрица доступа по областям, партиционирование событий) — фиксируется в ERD.md.
3. Append-only: статусы (воронки, регистрация, членство) изменяются через записи истории; исправление ошибочного статуса — корректирующая запись, не удаление.
4. Идентификация: один человек — одна основная запись; Telegram-аккаунты привязаны к ней; роли и интересы — отдельные связи.

## 2. Группы сущностей

| Группа | Сущности | Замечания |
|---|---|---|
| Identity | Users, Telegram Accounts, Roles, Permissions | основная запись пользователя |
| Geography | Countries, Languages, Market Status | страна — самостоятельная сущность с полями ТЗ §4.3 и статусами Research/Approved for Promotion/Test Market/Restricted/Disabled |
| Marketing | Sources (→ Traffic Sources), Campaigns, Ad Groups, Creatives, **Share Links, Referrers** (D-015) | идентификаторы ссылок: source, campaign, ad group, creative, language, destination funnel + ref/post; Share Links — генерированные тегированные ссылки распространителей |
| Audience | Interests, Intents, User Events | события — в аналитической области |
| CRM | Leads, Customers, Partners, Interactions | Lead содержит nullable-связь на User; конвертация лида в пользователя выполняет identity-resolution по telegram_account_id (без дублирования персоны, без потери истории); деталь — ERD |
| Team | Teams, Team Memberships, Assignments | модель доступа, не план вознаграждений |
| Funnels | Funnel Definitions, Funnel Stages, Stage History | определения воронок конфигурируемы и версионируются (Stage History ссылается на неизменяемую версию стадии) |
| Registration | Referral Links, Verification Records, Membership Status | Verification Records — append-only, кто/когда/основание; источник истины для маппинга на стадии воронки (BUSINESS_REQUIREMENTS §2) |
| Content | Sources (→ Content Sources), Content Items, Media Assets, Translations | материал → несколько языковых версий |
| AI | AI Tasks, AI Results, Classification Records | журнал каждого AI-вызова |
| Compliance | Rules, Approvals, Rights Records, Violations | права на медиа — обязательное поле для публикации |
| Publishing | Channels, Schedules, Publication Records | режимы Auto/Conditional/Manual Review |
| Analytics | Touch Events (вкл. referrer — D-015), Events, Aggregations, KPI Snapshots | first/last touch + промежуточные касания; единое определение «события» для Audience.User Events и Analytics.Events — ERD |
| Security | Audit Logs, Consents, Access Records, Sessions | согласия с возможностью отзыва |
| Operations | Notifications, Tasks, Jobs, Errors | фоновые задачи Celery |

## 3. Критические связи (из ТЗ §5.3)

- Один пользователь → несколько интересов; → несколько воронок.
- Один пользователь → одновременно клиент и партнёр (без дубликата записи).
- Один лид → назначен конкретному партнёру (Personal) или пулу с ответственным (Central).
- Один партнёр → входит в команду; один менеджер → управляет несколькими партнёрами.
- Один материал → несколько языковых версий; → используется в нескольких кампаниях.
- Один статус регистрации → история ручных подтверждений (кто, когда, основание).
- Одно касание (Touch Event) → ссылка на Share Link / Referrer и на пользователя (D-015).

## 4. Атрибуция (ТЗ §4.3 + D-015)

Каждая публичная ссылка несёт: source, campaign, ad group, creative, language, destination funnel (ТЗ §4.3) + **ref (код распространителя: partner / user / system / direct; внутренний ID и/или публичный юзернейм из параметров ссылки) и post (публикация, по возможности)**. Каждое касание хранит полный raw URL со всеми параметрами. Для пользователя сохраняются first touch и last touch; при наличии данных — промежуточные касания. Спецификация — `../02_MARKETING/ATTRIBUTION_MODEL.md`.

## 5. Что фиксируется на этапе ERD

Точные таблицы, колонки, типы, ограничения целостности, индексы, партиционирование событий аналитики, стратегия миграций (Alembic), политика бэкапа и его охват (БД / S3 / Redis) с RPO/RTO (`BACKUP_AND_RECOVERY.md`), переименование коллизий сущностей (см. §2), матрица доступа по областям данных, сущности Share Links / Referrers / Touch Events (D-015).
