# TEAM_DASHBOARD.md

Статус: **Approved** (MVP-009 — реализовано) · Источник: ТЗ §4.13 (Team Dashboard), §4.14 · Реализация: `/analytics/team` + frontend Dashboard/Reports
Связанные: TEAM_GROWTH.md, KPI_DICTIONARY.md, D-011

## 1. Метрики (реализованы MVP-009)

- Число партнёров (по ролям RBAC; TM — только его команды — D-018 interim).
- На партнёра: assigned_leads, consultations, registered_users (attribution через Lead.user_id).
- Active Partner — null (D-011 открыт; Registered ≠ Active).

## 2. Отложено

- Скорость обработки лидов (Response Time), задачи/просрочки, назначенные/неотработанные лиды — с Tasks-модулем; полный набор 11 метрик ТЗ §4.13 — по мере данных.
