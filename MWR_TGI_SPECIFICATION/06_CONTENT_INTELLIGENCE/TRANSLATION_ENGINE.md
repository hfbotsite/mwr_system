# TRANSLATION_ENGINE.md

Статус: **Approved** (MVP-008, ручной режим) · Источник: ТЗ §4.11 (Multilingual Adaptation), §7.2-12 · Реализация: `app/models/content.py::ContentTranslation`, `app/services/content.py::upsert_translation`, `app/api/v1/content.py`
Связанные: AI_CONTENT_PROCESSING.md, AUTO_PUBLISHING.md, D-008

## 1. Ручной режим (MVP-008)

- `content_translations`: перевод материала на RU/EN, upsert по (item, language) — current-state; `status`: draft | ready.
- Приёмочный сценарий ТЗ §7.2-12 («AI переводит публикацию на второй язык, не изменяя фактические условия») — при появлении AI-переводчика (D-008); сейчас переводы вводит человек, факты сохраняются 1:1.
- Публикация может ссылаться на перевод (`translation_id`): текст берётся из перевода, гейты проверяют текст перевода.

## 2. Отложено

- AI-перевод через LLM-адаптер (после D-008) с журналированием в `ai_results` и тем же правилом «перевод не меняет условия».
- Автоматический язык перевода «второй язык пары» (ru↔en).

## 3. Инварианты

- Один перевод на (item, language) — `uq_content_translations_item_lang`.
- Перевод принадлежит одному материалу (`content_item_id`, RESTRICT); публикация с чужим переводом → 422.
