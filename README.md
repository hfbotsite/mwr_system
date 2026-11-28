# MWR System — Travel Growth Intelligence Platform (TGI)

Независимая международная маркетинговая платформа привлечения, квалификации и конвертации потенциальных участников клуба путешествий (продукты MWR Life / Travel Advantage), а также развития партнёрской организации. Telegram (Router Bot + Mini App) — центральная точка сбора аудитории; Web-панель — аналитический центр всей системы.

> **Юридически важное:** платформа **НЕ является** официальным сайтом или системой MWR Life / Travel Advantage и не должна создавать такое впечатление. Все публикации сопровождаются припиской `MWR Life INDEPENDENT DISTRIBUTOR` / `Travel Advantage INDEPENDENT DISTRIBUTOR` по правилам `MWR_TGI_SPECIFICATION/10_COMPLIANCE/`.

## Статус проекта

**Phase 0 — Product Discovery & System Design** (только документация, без программирования). Разработка MVP начинается после обсуждения и утверждения пакета документации.

## Карта документации

| Каталог | Содержание |
|---|---|
| `MWR_TGI_SPECIFICATION/00_PROJECT_OVERVIEW/` | устав проекта, бизнес-цели, границы, глоссарий |
| `01_BUSINESS_REQUIREMENTS/` | бизнес-требования, аудитории, три контура |
| `02_MARKETING/` | стратегия привлечения, трафик, кампании, страны, атрибуция |
| `03_USER_EXPERIENCE/` | персоны, сценарии, интенты, диалоги бота, Mini App |
| `04_TELEGRAM/` | Router Bot, каналы RU/EN, deep links, уведомления |
| `05_CRM_AND_TEAM/` | CRM, лиды, воронки, команда, роли, ручная верификация |
| `06_CONTENT_INTELLIGENCE/` | конвейер автоматизации контента |
| `07_AI_ENGINE/` | AI-компоненты и guardrails |
| `08_WEB_ADMIN/` | административная панель |
| `09_ANALYTICS/` | KPI и аналитика |
| `10_COMPLIANCE/` | обязательные ограничения и гейты |
| `11_TECHNICAL_ARCHITECTURE/` | архитектура, данные, API, инфраструктура |
| `12_SECURITY_AND_QA/` | безопасность, тестирование, критерии приёмки |
| `13_PROJECT_MANAGEMENT/` | план, риски, журнал решений, управление изменениями |

Файлы со статусом **Planned** — заготовки, заполняются в соответствующих фазах. Утверждённые решения и открытые вопросы — `MWR_TGI_SPECIFICATION/13_PROJECT_MANAGEMENT/DECISION_LOG.md`.

## Как работать

- Правила для AI-разработчика: корневой `AGENTS.md` (источник истины, compliance-инварианты, стек, процесс).
- SDLC-процесс: `/sdlc-plan` → `/sdlc-implement` → `/sdlc-test` → `/sdlc-review`; статус — `/sdlc-status`.
- Любое изменение утверждённой концепции — только через запись в `DECISION_LOG.md`.
- Исходное ТЗ: «Техническое задание на создание независимой международной системы привлечения клиентов MWR Life / Travel Advantage» (PDF владельца проекта; ссылки на разделы в документах имеют вид «ТЗ §N»).

## Запуск для разработки (MVP-001 / MVP-001b)

> Аутентификация (MVP-001b, см. `MWR_TGI_SPECIFICATION/12_SECURITY_AND_QA/ACCESS_CONTROL.md`): люди — сессии `POST /api/v1/auth/login` (Bearer-токен, TTL 7 дней), сервисы (бот, фоновые задачи) — заголовок `X-Internal-Key` (trusted service principal). Telegram initData — задача Mini App (MVP-006). В не-dev окружениях пустой/дефолтный `INTERNAL_API_KEY` роняет старт (fail-fast), Swagger/ReDoc отключены.

```bash
# 1. Окружение
cp .env.example .env

# 2. Инфраструктура (PostgreSQL + PostGIS, Redis)
docker compose up -d db redis

# 3. Backend-зависимости (Windows / Git Bash)
cd backend
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"

# 4. Миграции + сид ролей/прав — ВНУТРИ КОМПОЗ-СЕТИ.
#    Хост-порт 5432 на этой машине занят нативным сервисом PostgreSQL, поэтому
#    БД контейнера доступна только как host `db` внутри сети compose
#    (asyncpg к localhost:5432 попадает в чужой сервер).
docker compose run --rm -e DATABASE_URL=postgresql+asyncpg://tgi:tgi@db:5432/tgi api alembic upgrade head

# 4b. Bootstrap владельца (логин owner'а в API):
docker compose run --rm -e DATABASE_URL=postgresql+asyncpg://tgi:tgi@db:5432/tgi api \
  python -m app.cli create-owner --email owner@example.com --password '<strong-password>'

# 5. API: docker compose up -d api → http://127.0.0.1:8001
#    Локальный uvicorn (без контейнера) к контейнерной БД не подключится —
#    используйте compose-api, пока host-порт для db не выделен.

# 6. Тесты (SQLite по умолчанию):
.venv/Scripts/pytest -v
#    Тот же набор против PostgreSQL — контейнерный прогон «из коробки»
#    (сервис api-test, dev-стадия образа с tests/ и lock-зависимостями):
docker compose run --rm api-test
```

Примечания:
- в `docker-compose.yml` API публикуется только на loopback `127.0.0.1:8001` (порт 8000 занят другим локальным проектом); db без host-порта, redis — `127.0.0.1:6379`;
- `backend/requirements.lock` — зафиксированные версии (включая dev-зависимости; на текущем масштабе допустимо); образ собирается из lockfile, dev-стадия (`target: dev`) добавляет `tests/` и запускает pytest — это сервис `api-test` (`profiles: ["test"]`);
- миграции гоняются из контейнера (`docker compose run … alembic …`), smoke-тест миграций (`tests/test_migrations.py`) ловит дрейф моделей и миграций на SQLite;
- загруженные фото постов (MVP-013) лежат в named volume `tgi_media` (`MEDIA_STORAGE_DIR=/app/media_storage`), общий для `api` (запись) и `bot` (доставка `send_photo`); при смене пути менять его в обоих сервисах;
- Windows Docker Desktop: прямой asyncpg-доступ к контейнерной БД через published port на этой машине невозможен (host 5432 занят нативным PostgreSQL) — это задокументированная особенность окружения, не баг продукта.

Health-check: `GET http://127.0.0.1:8001/health` (compose) — без авторизации. Защищённые эндпоинты `/api/v1/*`: `Authorization: Bearer <token>` (человек, полученный через `/auth/login`) ИЛИ `X-Internal-Key` (сервис, значение из `.env`).
