# TRANSLATION_ENGINE.md

Статус: **Approved** (MVP-008 ручной режим; MVP-017 Этапы 1–2: LLM-адаптер + AI-черновики) · Источник: ТЗ §4.11 (Multilingual Adaptation), §7.2-12 · Реализация: `app/models/content.py::ContentTranslation`, `app/services/content.py::upsert_translation`, `app/api/v1/content.py`
Связанные: AI_CONTENT_PROCESSING.md, AUTO_PUBLISHING.md, D-008

## 1. Ручной режим (MVP-008)

- `content_translations`: перевод материала на RU/EN, upsert по (item, language) — current-state; `status`: draft | ready.
- Приёмочный сценарий ТЗ §7.2-12 («AI переводит публикацию на второй язык, не изменяя фактические условия») — при появлении AI-переводчика (D-008); сейчас переводы вводит человек, факты сохраняются 1:1.
- Публикация может ссылаться на перевод (`translation_id`): текст берётся из перевода, гейты проверяют текст перевода.

## 2. Отложено

- Реализовано Этапами 1–2 MVP-017 (D-008: провайдер Z.ai/GLM): адаптер `app/services/llm.py` (секреты в .env, fail-fast), `POST /content/items/{id}/translations/ai-draft` (content:manage) — детерминированная сверка фактов §7.2-12 (числа 1:1), черновик сохраняется со статусом `draft`, журнал `ai_results`. UI: кнопка «AI-перевод» в Студии + страница /translations. Автоперевод «второй язык пары» — §4 (бэклог).

## 3. Инварианты

- Один перевод на (item, language) — `uq_content_translations_item_lang`.
- Перевод принадлежит одному материалу (`content_item_id`, RESTRICT); публикация с чужим переводом → 422.
