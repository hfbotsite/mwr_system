# CONTENT_PARSING.md

Статус: **Approved** (MVP-008) · Источник: ТЗ §4.11 (Content Extraction) · Реализация: `app/services/content.py::default_rss_fetcher` + `ingest_source`
Связанные: CONTENT_SOURCES.md, AI_CONTENT_PROCESSING.md, MEDIA_LIBRARY.md

## 1. Что извлекается сейчас (MVP-008)

- RSS/Atom-фиды: `title`, `link` (→ `external_url`, дедупликация), `description` (→ `body_text`), `pubDate` (→ `original_published_at`).
- Извлечение через stdlib XML-парсер (namespace-agnostic по локальному имени тега); httpx с timeout=15 и follow_redirects.
- Ошибки даты не прерывают элемент (`published_at=None`).

## 2. Что отложено

- Playwright-адаптер для HTML-страниц (стек зафиксирован; адаптер добавляется без переработки конвейера — интерфейс fetcher).
- Изображения/видео из лент → `media_assets` (сейчас медиа регистрируются вручную с правами).
- OCR/Whisper (ТЗ стек) — при появлении медиа-конвейера.

## 3. Инварианты

- Дедупликация обязательна (`uq_content_items_external_url`); повторный ingest не создаёт дублей.
- Элементы живут в статусе `discovered` до классификации; удаление элементов конвейером не предусмотрено (аудит).
