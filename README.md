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

## Запуск для разработки (MVP-001)

> Аутентификация `/api/v1/*` сейчас — placeholder `X-Internal-Key` до заполнения `ACCESS_CONTROL.md` (см. DECISION_LOG, технический вопрос 4). Это НЕ финальная схема доступа.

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

# 5. API: docker compose up -d api → http://127.0.0.1:8001
#    Локальный uvicorn (без контейнера) к контейнерной БД не подключится —
#    используйте compose-api, пока host-порт для db не выделен.

# 6. Тесты (SQLite по умолчанию):
.venv/Scripts/pytest -v
#    Тот же набор против PostgreSQL (в сети compose):
docker compose run --rm -u root -v "$(pwd -W 2>/dev/null || pwd)/backend/tests:/app/tests" \
  -e TEST_DATABASE_URL=postgresql+asyncpg://tgi:tgi@db:5432/tgi \
  api sh -c "pip install -q pytest pytest-asyncio httpx aiosqlite && python -m pytest -v"
```

Примечания:
- в `docker-compose.yml` API публикуется только на loopback `127.0.0.1:8001` (порт 8000 занят другим локальным проектом); db без host-порта, redis — `127.0.0.1:6379`;
- миграции гоняются из контейнера (`docker compose run … alembic …`), smoke-тест миграций (`tests/test_migrations.py`) ловит дрейф моделей и миграций на SQLite;
- Windows Docker Desktop: прямой asyncpg-доступ к контейнерной БД через published port на этой машине невозможен (host 5432 занят нативным PostgreSQL) — это задокументированная особенность окружения, не баг продукта.

Health-check: `GET http://127.0.0.1:8001/health` (compose) — без авторизации. Защищённые эндпоинты: заголовок `X-Internal-Key` (значение из `.env`).
