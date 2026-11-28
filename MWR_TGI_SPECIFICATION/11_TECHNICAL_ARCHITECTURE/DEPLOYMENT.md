# DEPLOYMENT.md

Статус: **Partial** (dev — полностью; прод — чеклист, требует одобрения владельца) · Источник: ТЗ §5.1, §6 · Реализация: Dockerfile (multi-stage base/dev), compose-профили
Связанные: INFRASTRUCTURE.md, BACKUP_AND_RECOVERY.md, DECISION_LOG тех.п.15

## 1. Dev (работает)

- `docker compose up -d db redis api` (+ `--profile bot` для бота, `--profile test` для api-test); миграции: `docker compose run --rm -e DATABASE_URL=…@db:5432/tgi api alembic upgrade head` (host 5432 занят нативным PG — только через сеть compose).
- После api-test: `alembic upgrade head` (схема пересоздана тестами).

## 2. Прод-чеклист (при деплое)

1. VPS + домен + HTTPS (reverse proxy). 2. `.env` с сильным INTERNAL_API_KEY (≥32), BOT_TOKEN, MINI_APP_URL, паролями БД. 3. `alembic upgrade head` на пустой БД → счётчики справочников. 4. create-owner CLI. 5. Бот-админ в каналы. 6. Бэкап-крон (BACKUP_AND_RECOVERY). 7. CSP-nonce middleware (тех.п.15). 8. Мониторинг (D-012). 9. Rate-limit proxy. 10. Тестовое восстановление.

## 3. Откат

`alembic downgrade <rev>` (цепочка полная, проверена); образы версонируются тегами git.
