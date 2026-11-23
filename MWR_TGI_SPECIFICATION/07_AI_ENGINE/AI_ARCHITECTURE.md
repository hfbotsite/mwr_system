# AI_ARCHITECTURE.md

> **Статус:** **Approved** (MVP-005 — базовая архитектура; развивается по мере AI-модулей)
> **Источник:** ТЗ §4.12 (AI-функции, запреты, журналирование), §5.3/§5.4 · SYSTEM_ARCHITECTURE.md §5.4
> **Реализация:** `backend/app/services/intent_engine.py` (протокол + KeywordIntentEngine), `backend/app/models/audience.py` (`ai_results`)
> **Связанные:** AI_GUARDRAILS.md, INTENT_ENGINE.md, INTENT_DETECTION.md, DECISION_LOG (D-008 — AI-провайдер открыт)

## 1. AI Orchestration Layer (концепция)

AI-функции — **логические роли на общем оркестрационном слое**, не восемь автономных сервисов (ТЗ §4.12; SYSTEM_ARCHITECTURE §5.4): Intent Agent, Qualification Agent, Content Agent, Translation Agent, Fact-check Agent, Compliance Agent, Analytics Agent, Team Growth Agent.

Слой в MVP реализуется как **внутренний интерфейс-протокол Python** (`app.services.intent_engine.IntentEngine`): бизнес-модули (бот, CRM, будущий контент) вызывают `classify(...)` и не знают, какой движок за ним стоит. Внешние вызовы — только через адаптеры (инвариант AGENTS.md: смена AI-провайдера не должна требовать переработки CRM или бота).

## 2. Движки: детерминированный базлайн + место под LLM

* **KeywordIntentEngine** (MVP-005) — детерминированный keyword-базлайн, **НЕ-LLM**: без внешних вызовов, без сети, полностью воспроизводимый (INTENT_ENGINE.md). Смена провайдера D-008 не требуется.
* **LLM-адаптер** — появится после закрытия D-008 (выбор провайдера): класс, реализующий тот же протокол `IntentEngine` (метод `async classify(text, language) -> IntentSuggestion`), подключается заменой фабрики `get_intent_engine()`; вызывающий код, журналирование и guardrails остаются без изменений.

Каждый движок обязан сообщать свой идентификатор (`model_id`), который попадает в журнал: для keyword-базлайна — `keyword-ru-en-v1`.

## 3. Журналирование ai_results (ТЗ §4.12 — инвариант)

**Каждый вызов IntentEngine журналируется** в append-only таблицу `ai_results` — включая вызовы без совпадений:

| Поле | Содержание (ТЗ §4.12) |
|---|---|
| `input_text` | входные данные (усечение до 1000 символов) |
| `output_json` | результат: `{"intent": <код|null>, "matched": [...]}` |
| `model` | модель/движок (`keyword-ru-en-v1`, позже — id LLM) |
| `created_at` | время вызова (CURRENT_TIMESTAMP) + индекс (task_type, created_at) |
| `confidence` | уверенность (NULL, если совпадений нет) |
| `review_status` | результат последующей проверки: `pending` / `confirmed` / `rejected` / `corrected` (INTENT_DETECTION.md §6) |
| `blocked_reason` | причина блокировки (guardrails; зарезервировано — заполняется будущими проверками) |

Заполнение: `classify_and_log(...)` — классификация + запись журнала одним шагом; duration округляется до миллисекунд.

## 4. Запреты

Все запреты AI и правило «AI предлагает — решает человек/пользователь» зафиксированы в `AI_GUARDRAILS.md` и обязательны для любого движка на оркестрационном слое (настоящие и будущие).

## 5. Статус реализации

| Компонент | Статус |
|---|---|
| Orchestration Layer (протокол + фабрика) | реализовано (MVP-005) |
| KeywordIntentEngine (intent_detection) | реализовано (MVP-005) |
| ai_results журналирование | реализовано (MVP-005) |
| LLM-адаптер | TODO — после D-008 |
| Остальные агенты (Qualification, Content, Translation, Fact-check, Compliance, Analytics, Team Growth) | TODO — по своим фазам (IMPLEMENTATION_ROADMAP) |
