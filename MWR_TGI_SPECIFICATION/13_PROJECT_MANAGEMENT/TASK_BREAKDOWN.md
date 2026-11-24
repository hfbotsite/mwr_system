# TASK_BREAKDOWN.md

Статус: **Approved** (MVP-001…011 выполнены; статус по инкрементам) · Источник: ТЗ §8, §11 · Актуальный план — IMPLEMENTATION_ROADMAP.md
Связанные: DECISION_LOG (D-017 старт, гейт-процедура), IMPLEMENTATION_ROADMAP.md

## 1. Выполнено

| Инкремент | Коммит/merge | Объём |
|---|---|---|
| Phase 0 документация | 0f6a456→a416aca | каркас 00–13 + ключевые доки + ревью #1 |
| MVP-001/001a фундамент | merge ace5df3 | FastAPI/SQLAlchemy/Alembic/compose, identity 8 таблиц, RBAC v1 |
| MVP-001b hardening | (ветка) | session auth, ACCESS_CONTROL, api-test, lockfile |
| MVP-002/002a CRM+команда | merge f7c9ef0 | teams/leads/funnels append-only/RBAC v2, скоупы |
| MVP-003/003a регистрация | merge 6e3725b | 7 статусов верификации, consultations, mentors, RBAC v3 |
| MVP-004/004a Router Bot | merge 7cc4f86 | aiogram, share links D-015, touch events, outbox, countries, RBAC v4 |
| MVP-005/005a Intent | merge b468e31 | 5 intents, self-declaration, keyword engine, ai_results |
| MVP-006/006a Mini App | merge c2ace84 | initData auth, /me/*, consents, 10 разделов, CSP |
| MVP-007 Web Admin | (ветка 89a648a) | admin UI + ERD/API_SPEC docs |
| MVP-008 Content core | (ветка c7b8880) | sources/ingestion/classification/gates/publications, RBAC v6 |
| MVP-009 Analytics | (ветка 07fc40e) | /analytics/*, retry, RBAC v7, 6 доков |
| MVP-010 Expenses | (ветка a9bab3d) | campaign_expenses, cost/cpc/cpl, retry UI |
| MVP-011 Admin sections | (ветка ce8517f) | Audience/Campaigns/Compliance/AI Analytics, scheduled ingestion |

## 2. Далее (после гейтов 28.11)

1. Гейты qa/reviewer/security по 007…011 → merge 5 веток → D-024…D-027.
2. MVP-012: Identity-resolution лид↔пользователь (ERD п.1), расходы не-ссылочного уровня (D-013), Performance Feedback UI полный.
3. MVP-013+: Translations AI (D-008), Scheduler окна (Celery Beat), Geo Analytics (MapLibre), Content Intelligence генерация/факт-чек LLM.

## 3. Правила

- Каждый инкремент: developer(-эквивалент) → qa → reviewer/security → merge; ID задачи в коммитах; миграции с downgrade.
