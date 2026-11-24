# KPI_DICTIONARY.md

Статус: **Approved** (MVP-009) · Источник: ТЗ §4.14 · Реализация: `app/api/v1/analytics.py`
Связанные: DASHBOARD.md, REPORTING.md, BUSINESS_OBJECTIVES.md

## 1. Словарь показателей → источники данных (MVP-009)

| KPI (ТЗ §4.14) | Статус | Где брать |
|---|---|---|
| Active Customers | частично: `memberships_active` (счётчик фактов active_membership_confirmed) | /analytics/overview |
| New Registrations | `registrations_confirmed` | /analytics/overview |
| Active Memberships | `memberships_active` | /analytics/overview |
| Retention | `retained_customers_reached` + статусы верификаций | /analytics/retention |
| Churn | `registrations_rejected` + loss_reasons (по пользователям — карточка) | /analytics/retention |
| Customer Acquisition Cost | **null** — расходы кампаний не хранятся (D-013 валюта; будущая сущность expenses) | /analytics/campaigns (cost/cpc = null) |
| Partner Leads / Qualified Partners | частично: `assigned_leads` по партнёрам; Qualified — стадия partner-воронки | /analytics/team |
| New Partner Registrations | партнёры с ролью partner (RBAC) — РАЗЛИЧАТЬ: CRM-роль ≠ статус Registered Partner (ТЗ §4.7) | /analytics/team (note) |
| Active Partners | **null** — критерий D-011 открыт (только ручная отметка) | /analytics/team (active_partners_metric=null) |
| Partner Retention | будущая задача | — |
| Leads per Partner | `assigned_leads` | /analytics/team |
| Conversion per Partner | `registered_users` | /analytics/team |
| Response Time | будущая задача (нет метрик времени ответа) | — |
| Customer Growth per Partner | `registered_users` (динамика — со временем) | /analytics/team |
| Active Team Members | пользователи команд (RBAC-membership) | /analytics/team, overview |
| Team Growth Rate | динамика — требуется история | будущая задача |
| Cost per Click/Subscriber/Qualified Lead/Active Customer | **null** (расходы не хранятся) | /analytics/campaigns |
| Campaign ROI | **null** — требует достоверных доходов/расходов | — |

## 2. Правила

- В отчётах разделять подтверждённые факты / расчётные показатели / AI-гипотезы (ТЗ §4.14) — эндпоинты отдают только факты из БД.
- null в ответе означает «данных нет», никогда «0».
- Расширение словаря — через новые эндпоинты и запись в документе (источник истины — БД, не ручные сводки).
