# CUSTOMER_GROWTH.md

Статус: **Approved** (MVP-012: воронка и верификация реализованы) · Источник: ТЗ §2.1, §4.6 · Реализация: `funnel_stages` (customer, 10 стадий), `user_funnel_stage_history` (append-only), ручная верификация (MVP-003)
Связанные: BUSINESS_REQUIREMENTS §2, REGISTRATION_VERIFICATION.md, PARTNER_FUNNEL.md

## 1. Воронка (10 стадий, ТЗ §4.6)

Visitor → Subscriber → Engaged → Travel Interested → Membership Interested → Qualified Customer → Registration Pending → Registered → Active Customer → Retained Customer.

Канонические коды/имена — `seed.py::FUNNEL_STAGES` (customer).

## 2. Отслеживаемые даты (ТЗ §4.6)

Реализованы в `GET /users/{id}/registration` (MVP-003): first_contact, terms_requested (customer membership_interested), consultation, referral_link_sent, registration_confirmed, activity_confirmed, last_check; loss_reasons.

## 3. Правила

- Запись стадий — append-only (история не удаляется); «первый контакт» = первый вход в любую воронку.
- Регистрация ≠ Active Customer до ручного подтверждения (инвариант 8).
- Триггеры квалификации — D-010 (открыто): стадии пишутся вручную ответственным.
- Независимый дистрибьютор — приписка обязательна на материалах (D-016).

## 4. Отложено

- Автотриггеры стадий (после D-010); current-stage распределение — MVP-012 (REPORTING/funnel).
