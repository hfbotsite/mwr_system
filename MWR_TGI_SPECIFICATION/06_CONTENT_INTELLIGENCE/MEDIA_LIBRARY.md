# MEDIA_LIBRARY.md

Статус: **Approved** (MVP-008, минимальный реестр прав; MVP-013 — загрузка фото) · Источник: ТЗ §4.11 (Media Library), §4.15 (права) · Реализация: `app/models/content.py::MediaAsset`, `app/api/v1/content.py`, `app/api/v1/media_upload.py`, `app/services/media_storage.py`
Связанные: MEDIA_RIGHTS.md (полная спецификация — заполняется), AUTO_PUBLISHING.md, PUBLICATION_GATES.md

## 1. Реестр прав (MVP-008)

- `media_assets`: привязка к `content_item` (nullable), `file_key` (S3-совместимый ключ), `rights_status` (`unknown` | `confirmed` | `denied`), `rights_note`, `created_by`.
- Значение по умолчанию — **unknown**: публикация материала с медиа без `confirmed` блокирует режим **auto** (гейт `run_gates`); conditional/manual_review — с одобрением (PUBLICATION_GATES.md).
- PATCH статуса прав — `content:manage`; основание хранится в `rights_note`.

## 2. Загрузка фото (MVP-013)

- `POST /api/v1/content/items/{item_id}/media/upload` — multipart/form-data (`content:manage`); jpeg/png/webp ≤ 10 МБ; item проверяется на существование (404). Валидация: объявленный content-type + расширение **и** magic-байты содержимого (клиентские заголовки — не доверенный источник). Основание прав — `rights_note='own staff upload'` (D-027). **Лимит: максимум 10 АКТИВНЫХ (не denied) ассетов на item** (422 при превышении — лимит Telegram media group; Studio позволяет выбрать до 10 файлов за раз). Отзыв прав битого ассета (PATCH → denied) освобождает слот квоты для загрузки замены (D-028 recovery).
- Хранение — локальная директория (`MEDIA_STORAGE_DIR`, реальная env-переменная, не поле Settings), ключ `media_assets.file_key` относительный с POSIX-разделителями; защита от path traversal (`resolve_media_path`). S3-адаптер заменяет хранение при выделении бакета (ключ уже смоделирован).
- Собственная загрузка персоналом → `rights_status = 'confirmed'` сразу (права у платформы, D-027).
- Delivery (D-028, media group — MVP-014): confirmed-ассеты, **новейшие первыми** (max id). 1 фото → `send_photo`; **2–10 → одна `send_media_group`** (caption с припиской — на первом элементе группы, остальные без caption; `published_message_id` = id ПЕРВОГО сообщения группы). Все файлы резолвятся и проверяются ДО вызова Telegram: отсутствие любого файла → публикация `failed` целиком (без частичной отправки и без тихого текста). Восстановление (D-050: «Повторить» удалено): восстановить файл **или** явно отозвать права битого ассета (PATCH → denied), затем удалить материал и создать его заново — группа уйдёт из оставшихся confirmed. Через upload >10 ассетов невозможно; через реестр прав (`POST /media`) — возможно, доставка ограничена 10 новейшими.
- **Caption-гейт**: у фото-поста приписка Independent Distributor обязана попадать в первые 1024 символа caption (title + body); иначе hard-блок auto/conditional («attribution beyond photo caption limit»), Manual Review доступен. Для media group caption показывается с первого элемента — гейт покрывает группу. Окно гейта считается от **публикуемого** заголовка (translation.title при переводе — тот же источник, что `_publication_text`); income-claims скан тоже покрывает заголовок перевода. Текстовые посты (4000) не ограничены этим гейтом.
- Отзыв прав после approve (`rights_status` → denied): ассет не выбирается; если это было единственное фото — уходит текст (консервативно); восстановление фото — вернуть confirmed, затем удалить материал и создать публикацию заново (D-050). Наличие denied-ассетов на item даёт soft-block auto («media rights not confirmed», MVP-008 семантика) — публикация после отзыва идёт через Manual Review.
- Известные ограничения (принятые, security-гейт): orphan-файл при сбое commit после записи — cleanup не реализован; count-then-insert квота без блокировки — две параллельные загрузки теоретически могут превысить лимит (staff-only).

## 3. Отложено

- S3-совместимое хранилище (замена локальной директории через адаптер), thumbnails, привязка к Translation (сейчас — к Item), автоматическое извлечение медиа из лент (CONTENT_PARSING.md §2), search by rights, DELETE-эндпоинт ассетов, discoverable recover-действие в Compliance UI.
- Инвариант: публикация без подтверждённых прав запрещена (AGENTS.md инвариант 5; ТЗ §4.15 п.8).
