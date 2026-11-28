# INFRASTRUCTURE.md

Статус: **Approved** (MVP-001…011 — dev-инфраструктура; прод-деплой — по чеклисту тех.п.15, требует вашего одобрения) · Источник: ТЗ §6.1
Связанные: DEPLOYMENT.md, BACKUP_AND_RECOVERY.md, SYSTEM_ARCHITECTURE.md

## 1. Dev (реализовано)

- docker-compose: `db` (postgis:16-3.4, healthcheck, loopback-only), `redis`, `api` (FastAPI, 127.0.0.1:8001), `bot` (profile bot), `api-test` (profile test, pytest против PG).
- Миграции Alembic 0001→0014; smoke-тест цепочки в тестах.
- Требование: перед стартом api/bot — `alembic upgrade head`; после изменения кода — `docker compose build api` (stale-образ ловушка задокументирована).

## 2. Прод (чеклист, ТЗ §6.1 — будущий)

- VPS 4 vCPU / 8 GB; PostgreSQL+PostGIS, Redis, S3-совместимое хранилище; Docker Compose; ежедневные бэкапы вне VPS (BACKUP_AND_RECOVERY.md); домен WTI + HTTPS; MONITORING (CPU/RAM/DB/очереди/ошибки); CSP-nonce (тех.п.15); лимиты памяти контейнеров (D-012).

## 3. Бюджет

€45–85/мес (ТЗ §6.1) — ориентир, пересчёт после выбора AI-провайдера (D-008) и карт (тех.п.6).
