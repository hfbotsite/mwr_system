# MEDIA_LIBRARY.md

Статус: **Approved** (MVP-008, минимальный реестр прав; MVP-013 — загрузка фото) · Источник: ТЗ §4.11 (Media Library), §4.15 (права) · Реализация: `app/models/content.py::MediaAsset`, `app/api/v1/content.py`, `app/api/v1/media_upload.py`, `app/services/media_storage.py`
Связанные: MEDIA_RIGHTS.md (полная спецификация — заполняется), AUTO_PUBLISHING.md, PUBLICATION_GATES.md

## 1. Реестр прав (MVP-008)

- `media_assets`: привязка к `content_item` (nullable), `file_key` (S3-совместимый ключ), `rights_status` (`unknown` | `confirmed` | `denied`), `rights_note`, `created_by`.
- Значение по умолчанию — **unknown**: публикация материала с медиа без `confirmed` блокирует режим **auto** (гейт `run_gates`); conditional/manual_review — с одобрением (PUBLICATION_GATES.md).
- PATCH статуса прав — `content:manage`; основание хранится в `rights_note`.

## 2. Загрузка фото (MVP-013)

- `POST /api/v1/content/items/{item_id}/media/upload` — multipart/form-data (`content:manage`); jpeg/png/webp ≤ 10 МБ; item проверяется на существование (404).
- Хранение — локальная директория (`MEDIA_STORAGE_DIR`, по умолчанию `./media_storage`), ключ `media_assets.file_key` относительный; защита от path traversal (`resolve_media_path`). S3-адаптер заменяет хранение при выделении бакета (ключ уже смоделирован).
- Собственная загрузка персоналом → `rights_status = 'confirmed'` сразу (права у платформы).
- Delivery: при наличии подтверждённого фото бот отправляет пост через `send_photo` (текст — caption, ≤ 1024 символов); если файл отсутствует в хранилище — публикация `failed` (без тихой отправки текстом; retry возвращает в `approved`).

## 3. Отложено

- S3-совместимое хранилище (замена локальной директории через адаптер), thumbnails, привязка к Translation (сейчас — к Item), автоматическое извлечение медиа из лент (CONTENT_PARSING.md §2), search by rights, media-group для нескольких фото на пост.
- Инвариант: публикация без подтверждённых прав запрещена (AGENTS.md инвариант 5; ТЗ §4.15 п.8).
