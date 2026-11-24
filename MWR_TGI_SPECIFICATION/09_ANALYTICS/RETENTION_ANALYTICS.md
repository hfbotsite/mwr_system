# RETENTION_ANALYTICS.md

Статус: **Approved** (MVP-009, снапшот) · Источник: ТЗ §4.14 (Retention/Churn) · Реализация: `GET /analytics/retention`
Связанные: REGISTRATION_VERIFICATION.md, CUSTOMER_FUNNEL.md, REPORTING.md

## 1. Метрики (снапшот фактов)

- `verifications_by_status` — распределение фактов верификации по 7 статусам.
- `retained_customers_reached` — пользователи, достигшие стадии `retained_customer` (cumulative).
- Churn-причины — в loss_reasons карточки пользователя; агрегация по причинам — будущая доработка.

## 2. Отложено

- Когортное удержание (по месяцам), жизненный цикл, churn rate по периодам — требуется история наблюдений (сейчас — снапшот фактов).
