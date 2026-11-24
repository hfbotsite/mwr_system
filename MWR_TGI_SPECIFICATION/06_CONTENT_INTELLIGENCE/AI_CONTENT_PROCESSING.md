# AI_CONTENT_PROCESSING.md

Статус: **Approved** (MVP-008) · Источник: ТЗ §4.11 (AI Classification, Fact Verification, Content Generation), §4.12 · Реализация: `app/services/content.py::classify_content` (+ журнал `ai_results`), `run_gates` (Fact/Compliance-часть)
Связанные: AI_ARCHITECTURE.md, AI_GUARDRAILS.md, INTENT_ENGINE.md, PUBLICATION_GATES.md

## 1. AI Classification (реализовано — детерминированный базлайн)

- Keyword-классификатор `content-classifier-v1` (RU/EN стемы, как IntentEngine): определяет `topic` (travel/membership/business) и `audience` (customer/partner); отсутствие матча — None.
- Каждый вызов журналируется в `ai_results` (task_type='content_classification', вход ≤1000, выход ≤500, model, duration) — инвариант ТЗ §4.12.
- Классификация НЕ публикует и НЕ квалифицирует: только размечает материал (статус → `classified`).

## 2. Fact Verification (частично — гейты)

- Проверка актуальности/условий полноценно требует LLM (D-008) — сейчас: keyword-scan доходных заявлений (INCOME_CLAIMS patterns) → только Manual Review; устаревание материалов — ручной процесс.
- Проверка прав на медиа — MEDIA_RIGHTS.md (rights_status registry, реализовано).

## 3. Multilingual Adaptation + Content Generation

- Переводы RU/EN — ручной ввод (`content_translations`, upsert по языку, TRANSLATION_ENGINE.md); AI-перевод — после D-008 (требование ТЗ §7.2-12: перевод не меняет фактические условия).
- Генерация заголовка/текста/CTA — после D-008; сейчас ручная композиция (`POST /content/items`).

## 4. Запреты (AI_GUARDRAILS.md)

- AI не публикует, не подтверждает права, не меняет статусы публикации; предложения классификации — всегда проверяемы человеком; журналирование обязательно.
