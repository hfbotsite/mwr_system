# IMPLEMENTATION_ROADMAP

Статус: Draft · Источник: ТЗ §7.3, §8, §10, §11 · Связанные: TASK_BREAKDOWN.md, `../12_SECURITY_AND_QA/ACCEPTANCE_CRITERIA.md`

## Phase 0 — Product Discovery & System Design (без программирования)

| Блок | Содержание | Результат | Статус |
|---|---|---|---|
| Дни 1–2. Бизнес-модель | цели, аудитория, клиентская/партнёрская модели, KPI, ограничения MWR Life | Business Requirements | **выполнено (draft): PROJECT_CHARTER, BUSINESS_OBJECTIVES, BUSINESS_REQUIREMENTS** |
| Дни 3–4. Пользовательские сценарии | personas, journeys, intent detection, диалоги, воронки | User Flow Specification | заготовки готовы (`03_USER_EXPERIENCE/*`, `05_CRM_AND_TEAM/*_FUNNEL.md`) — заполнить |
| Дни 5–6. CRM и команда | карточки, модели, гибридное распределение, иерархия, роли, ручная регистрация | CRM & Team Architecture | заготовки готовы — заполнить |
| Дни 7–8. Контент и AI | источники, обработка, переводы, публикации, compliance-гейты, intent engine | AI & Content Specification | заготовки готовы — заполнить |
| Дни 9–10. Архитектура | схема, модули, ERD, API, интеграции, инфраструктура | Technical Architecture | **выполнено (draft): SYSTEM_ARCHITECTURE, DATABASE_DESIGN**; ERD/API/INFRASTRUCTURE — после обсуждения |
| Дни 11–12. Интерфейсы | Web Admin, CRM, Team Dashboard, Mini App, RU/EN, прототипы | UI/UX Specification | заготовки готовы — заполнить |
| Дни 13–15. Ревью и утверждение | полнота, противоречия, риски, критерии приёмки, мастер-промпт разработчика | Approved Development Package | ревью #1 выполнено (architect + requirements-analyst); финал — после решений владельца |

Примечание ТЗ: 10–15 дней — план проектирования, не обещание готовности; согласование с MWR Life может увеличить срок.

## Порядок реализации MVP (ТЗ §11)

1. Единая модель пользователя и идентификации — **завершено: MVP-001 (merge `ace5df3`) + MVP-001b (session auth, ACCESS_CONTROL.md Approved, api-test, lockfile)**
2. CRM и командная структура — **завершено: MVP-002 + MVP-002a (teams, leads Personal/Central, append-only funnel history 10+9 стадий, RBAC-матрица v2 со скоупами)**. Следующий инкремент: ~~MVP-003~~ — **завершено: MVP-003 + MVP-003a (Registration Verification: 7 статусов ручного подтверждения append-only, сводка дат ТЗ §4.6, consultations, mentor assignments, RBAC-матрица v3 — 12 permissions; 124 теста, sqlite+postgres)**. Следующий инкремент: ~~MVP-004~~ — **завершено: MVP-004 + MVP-004a (Telegram Router Bot aiogram 3: регистрация/язык/страна, Share Links D-015 с само-референс-правилом, Touch Events, lead-роутинг partner→Personal / user→Central, notifications outbox, countries D-004 (59 стран), RBAC v4 16 permissions — D-021; 175 тестов sqlite+postgres)**. Следующий инкремент: ~~MVP-005~~ — **завершено: MVP-005 + MVP-005a (Intent Detection: справочник 5 намерений, self-declaration в боте с исправлением пользователем, KeywordIntentEngine-базлайн + журнал ai_results по ТЗ §4.12, LLM-адаптер после D-008; 233 теста sqlite+postgres)**. Следующий инкремент: ~~MVP-006~~ — **завершено: MVP-006 + MVP-006a (Telegram Mini App: Next.js + shadcn/ui, initData HMAC-авторизация с серверной проверкой и TTL, 10 разделов ТЗ §4.10, self-service /me/* API, согласия append-only с отзывом, consent-dialog, security-заголовки CSP/HSTS + prod-guard; 266 тестов sqlite+postgres)**. Pre-release чеклист Mini App — DECISION_LOG тех.п.15 (CSP-nonce, audience-binding, rate-limit — до публичного деплоя). Следующие инкременты: ~~MVP-007…012~~ — **ЗАВЕРШЕНЫ И ВЛИТЫ в main 28.11.2026** (Web Admin полный: 15 implemented/5 Reserved; Content Intelligence core+гейты; аналитика /analytics/*; кампании с расходами D-013; scheduled ingestion; RBAC v7; ERD/API_SPEC/33 дока Approved; 332+ теста sqlite, 328+ PG; независимые гейты qa/reviewer/security пройдены, fix-волны применены). Остаток роадмапа: Scheduler окна — **базово реализовано MVP-016 (окна доставки по каналам, UTC; Celery Beat для сложных расписаний — в бэклоге)**; Translations AI (D-008), Identity-resolution лид↔пользователь; далее — Content Intelligence генерация/факт-чек, кампании-креативы с API платформ, Reports экспорт. ~~Geo Analytics (MapLibre)~~ — **завершено: MVP-015 (29.11.2026)**: интерактивная карта мира /geo (Natural Earth offline + MapLibre, хороплет/hover/бейджи, поп-ап с перечнем пользователей; API /analytics/geo[/{} /users] с RBAC analytics:read + users:read D-018-скоуп)
3. Customer и Partner Funnels
4. Telegram Router Bot
5. Intent Detection
6. Mini App
7. Web Admin
8. Content Intelligence
9. Автоматическая публикация
10. Аналитика и AI Growth Engine

Не строго последовательно: после утверждения общих интерфейсов и моделей данных часть модулей — параллельно. Пакеты передачи (ТЗ §10): A — Business Specification, B — System Architecture, C — UX/UI & Functional Specification, D — AI Development Master Prompt (основа — корневой `AGENTS.md`).

## Критерии готовности MVP (ТЗ §7.3)

- работают две языковые версии (RU/EN);
- работают Router Bot и Mini App;
- созданы RU/EN каналы;
- работает Intent Detection;
- работают две самостоятельные воронки;
- CRM хранит пользователей и историю;
- работает гибридная модель распределения лидов;
- есть роли и права;
- регистрация подтверждается вручную;
- контентная система проходит заданные compliance-проверки;
- работает публикация разрешённого контента;
- доступна базовая аналитика;
- выполнены тесты безопасности и восстановления.

18 обязательных приёмочных сценариев — `../12_SECURITY_AND_QA/ACCEPTANCE_CRITERIA.md`.
