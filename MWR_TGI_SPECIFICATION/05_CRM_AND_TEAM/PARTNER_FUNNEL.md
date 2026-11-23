# PARTNER_FUNNEL.md

> **Статус:** **Approved** (MVP-003; часть доптребований ТЗ §4.7 — вне MVP, см. §4)
> **Источник:** ТЗ §4.7 · BUSINESS_REQUIREMENTS §3 · D-011 (открытый вопрос)
> **Реализация:** `backend/app/api/v1/funnels.py` (MVP-002: история стадий), `backend/app/api/v1/registrations.py` (MVP-003: консультации, наставники), `backend/app/models/seed.py` (справочник стадий)
> **Связанные:** CUSTOMER_FUNNEL.md, REGISTRATION_VERIFICATION.md, TEAM_HIERARCHY.md (модель «Наставник»)

## 1. Девять стадий партнёрской воронки (ТЗ §4.7)

Канонические коды стадий (`funnel_type = "partner"`; справочник `funnel_stages`, сид `app.models.seed.FUNNEL_STAGES`):

| № | Код | Название (RU) | Название (EN) |
|---|---|---|---|
| 1 | `income_interested` | Интерес к доходу | Income Interested |
| 2 | `business_interested` | Интерес к бизнесу | Business Interested |
| 3 | `qualified_partner_lead` | Квалифицированный лид-партнёр | Qualified Partner Lead |
| 4 | `consultation_requested` | Запрос консультации | Consultation Requested |
| 5 | `business_presentation` | Бизнес-презентация | Business Presentation |
| 6 | `registration_pending` | Регистрация ожидает | Registration Pending |
| 7 | `registered_partner` | Зарегистрированный партнёр | Registered Partner |
| 8 | `partner_onboarding` | Онбординг партнёра | Partner Onboarding |
| 9 | `active_partner` | Активный партнёр | Active Partner |

«Qualified Partner» в контуре Partner Growth (PROJECT_CHARTER §4) — это стадия 3 `qualified_partner_lead`; канонические имена стадий — здесь (BUSINESS_REQUIREMENTS §3).

История стадий — append-only (`user_funnel_stage_history`), стадии пишутся вручную ответственным: триггеры автоматической квалификации — открытый вопрос **D-010**.

## 2. Регистрация ≠ активный партнёр

**Правило (ТЗ §4.7, BUSINESS_REQUIREMENTS §3):** зарегистрированный партнёр ≠ реально работающий. Переход `registered_partner` → `active_partner` — только ручная отметка ответственного. Измеримый критерий Active Partner (наблюдаемая активность за конфигурируемый период) — открытый вопрос **D-011**; до его решения критерий не формализуется и не вычисляется системой.

## 3. Дополнительные требования ТЗ §4.7 — статус реализации (MVP-003)

| Требование (ТЗ §4.7) | Статус | Реализация |
|---|---|---|
| Отдельный контент для бизнес-аудитории | вне CRM/ MVP-003 | Content Intelligence (`../06_CONTENT_INTELLIGENCE/`), будущая задача |
| Компенсационная модель — только из разрешённых материалов компании | постоянное ограничение | `../10_COMPLIANCE/`, не кодифицируется в CRM |
| Фиксация факта консультации | **сделано (MVP-003)** | `consultations` (append-only): `POST /users/{id}/consultations` (`consultation_date?`, `summary?`, `note?`), `GET /users/{id}/consultations`; права — `funnel:write`/`funnel:read` + скоуп |
| Назначение наставника | **сделано (MVP-003)** | `mentor_assignments`: `POST /users/{id}/mentor` (`teams:manage` + скоуп; цель — пользователь с ролью `partner`), `GET /users/{id}/mentors` (`teams:read`) |
| Контроль onboarding | вне MVP-003 | отдельная сущность onboarding-шагов, будущая задача |
| История обучения | вне MVP-003 | будущая задача |
| Статистика привлечённых клиентов | вне MVP-003 | аналитика (`../09_ANALYTICS/`), будущая задача |
| Статистика развития команды | вне MVP-003 | аналитика, будущая задача |

## 4. Наставник (ТЗ §4.7 п.4)

- Сущность «Наставник» — GLOSSARY; логическая модель — TEAM_HIERARCHY.md (наставничество — часть логической модели доступа, **не** структура компенсационного плана MWR Life, ТЗ §9.2).
- Назначение = новая строка в `mentor_assignments` (`user_id`, `mentor_user_id`, `assigned_by`, `assigned_at`); наставник должен существовать и не совпадать с назначаемым (иначе 422); назначаемым может быть только пользователь с ролью `partner` (иначе 422).
- Повторное назначение **закрывает предыдущую открытую запись** (`ended_at`, `end_note='reassigned'`) — фиксация факта в составе логики назначения, не редактирование истории.
- Модель полномочий наставника в ТЗ не специфицирована — вопрос к владельцу при проектировании Partner Onboarding (TEAM_HIERARCHY.md).

## 5. Открытые вопросы / не реализовано

- **D-010 (Open):** триггеры автоматической квалификации стадий — стадии пишутся вручную.
- **D-011 (Open):** измеримый критерий Active Partner — переход только ручной отметкой.
- Контроль onboarding и история обучения — вне MVP-003 (отдельная сущность onboarding-шагов; будущая задача).
- Статистика привлечённых клиентов и развития команды — аналитика, будущая задача.
