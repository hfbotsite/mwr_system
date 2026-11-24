# MEDIA_LIBRARY.md

Статус: **Approved** (MVP-008, минимальный реестр прав) · Источник: ТЗ §4.11 (Media Library), §4.15 (права) · Реализация: `app/models/content.py::MediaAsset`, `app/api/v1/content.py`
Связанные: MEDIA_RIGHTS.md (полная спецификация — заполняется), AUTO_PUBLISHING.md, PUBLICATION_GATES.md

## 1. Реестр прав (MVP-008)

- `media_assets`: привязка к `content_item` (nullable), `file_key` (S3-совместимый ключ), `rights_status` (`unknown` | `confirmed` | `denied`), `rights_note`, `created_by`.
- Значение по умолчанию — **unknown**: публикация материала с медиа без `confirmed` блокирует режим **auto** (гейт `run_gates`); conditional/manual_review — с одобрением (PUBLICATION_GATES.md).
- PATCH статуса прав — `content:manage`; основание хранится в `rights_note`.

## 2. Отложено

- Хранение файлов (S3-загрузка через API), thumbnails, привязка к Translation (сейчас — к Item), автоматическое извлечение медиа из лент (CONTENT_PARSING.md §2), search by rights.
- Инвариант: публикация без подтверждённых прав запрещена (AGENTS.md инвариант 5; ТЗ §4.15 п.8).
