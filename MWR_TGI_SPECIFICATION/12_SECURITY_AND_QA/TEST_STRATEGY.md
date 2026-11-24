# TEST_STRATEGY.md

Статус: **Approved** (MVP-001…011 — реализованная стратегия) · Источник: ТЗ §7.1 · Реализация: `backend/tests/` (319 тестов), `docker compose --profile test run --build --rm api-test`
Связанные: ACCEPTANCE_CRITERIA.md, PERFORMANCE_REQUIREMENTS.md, ACCESS_CONTROL.md

## 1. Уровни и охват (фактически)

| Уровень | Среда | Объём | Покрытие |
|---|---|---|---|
| Unit/service (sqlite) | `pytest -q` | вся бизнес-логика: identity/auth/teams/leads/funnels/registrations/consultations/mentors/content/expenses/intents/analytics/seed/migrations | сервисный слой |
| Integration (PostgreSQL) | `docker compose --profile test run --build --rm api-test` | те же тесты против PG (asyncpg) | диалект-специфика, timestamptz, Numeric, partial index |
| Миграции | `tests/test_migrations.py` (upgrade→downgrade→upgrade sqlite) + ручной PG-прогон | дрейф моделей↔миграций | 0001→0014 |
| E2E API-сценарии | живой api + curl/скрипты (qa-гейты MVP-001…006) | сквозные роли/скоупы | acceptance ТЗ §7.2 |

## 2. Инфраструктура

- sqlite по умолчанию; PG — `TEST_DATABASE_URL` (api-test указывает на compose-БД; ловушка пересоздания схемы — tech.п.13, отдельная `tgi_test` — в бэклоге).
- `docker compose run --build --rm api-test` — из коробки; после прогона — `alembic upgrade head`.

## 3. Правила

- Реальные прогоны с выводом; «не заявлять успех без вывода»; ассерты 401/403/404/405/409/422 на каждый маршрут.
- Frontend: build + type-check + lint (юнит-тесты React — будущая задача).

## 4. Отложено

- CI (GitHub Actions: sqlite+PG, pip-audit, lint); нагрузочные (p95 ТЗ §6); frontend-юниты; контрактные тесты.
