# CONTENT_SOURCES.md

Статус: **Approved** (MVP-008) · Источник: ТЗ §4.11 (Source Monitoring) · Реализация: `backend/app/models/content.py` (ContentSource), `app/services/content.py::ingest_source`, `app/api/v1/content.py`
Связанные: D-009 (состав источников — открытый вопрос), AUTO_PUBLISHING.md, PUBLICATION_GATES.md

## 1. Реестр разрешённых источников

- **Изначально ПУСТ** (D-009): владелец добавляет источники вручную через API (`POST /content/sources`, `content:manage`). Конвейер обрабатывает только активные записи.
- Поля: `code` (уникальный), `name`, `kind` (`rss` | `manual`), `url`, `language`, `is_active`. `PATCH` — name/is_active (name null → 422).
- Правила из ТЗ: только разрешённые источники; публичность официальной публикации ≠ право копирования (права проверяются отдельно — MEDIA_RIGHTS.md).

## 2. Ingestion (Source Monitoring + Content Extraction)

- `POST /content/pipeline/ingest` (content:manage) — fetch + dedupe для активных `rss`-источников.
- Fetcher инъекцией (адаптер, ТЗ §5.1): сейчас — `default_rss_fetcher` (httpx + stdlib XML: title/link/description/pubDate); Playwright-адаптер для HTML-источников — будущая задача.
- Дедупликация по `external_url` (UNIQUE): повторные касания → skipped.
- Новые элементы: статус **discovered**. Ручные материалы (`kind='manual'`) создаются через `POST /content/items`.

## 3. Ограничения

- Kind=`html` (произвольные страницы) требует Playwright-адаптера — не реализовано в MVP-008.
- Ошибка сети/парсинга одного источника не останавливает остальные (per-source error в ответе ingestion).
- Rate-limit/интервалы мониторинга — отдельная задача (сейчас — ручной запуск ingestion).
