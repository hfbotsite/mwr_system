# BACKUP_AND_RECOVERY.md

Статус: **Approved** (MVP-012: процедуры; автоматизация — при деплое) · Источник: ТЗ §6 (Резервирование/Восстановление) · Реализация: документированные команды (DECISION_LOG тех.п.14)
Связанные: INFRASTRUCTURE.md, DEPLOYMENT.md, DATABASE_DESIGN.md

## 1. Охват бэкапов

| Компонент | Метод | Периодичность |
|---|---|---|
| PostgreSQL (данные + PostGIS) | `docker compose exec db pg_dump -U tgi -Fc tgi > backup_YYYYMMDD.dump` | ежедневно (cron на VPS) + перед миграциями |
| S3-медиа | синхронизация бакета | ежедневно |
| Redis | RDB по умолчанию (кэш/очереди — некритичны) | — |
| Конфигурация `.env` | ручная копия в секретное хранилище | при изменении |

**RPO 24ч; RTO ~1ч** (restore + пересоздание контейнеров).

## 2. Процедура восстановления

1. `docker compose up -d db` (чистый volume).
2. `docker compose exec -T db pg_restore -U tgi -d tgi --clean --if-exists backup.dump`.
3. `docker compose build api && docker compose up -d api`.
4. Проверка: `/health`, `alembic current`=head, счётчики справочников (roles=7, permissions=21, countries=59, funnel_stages=19, consent_types=2).
5. Smoke: login owner, GET /api/v1/users.

## 3. Обязательства до деплоя

- Ежедневный бэкап вне VPS; тестовое восстановление перед каждым значимым релизом (проверено при MVP-011).
