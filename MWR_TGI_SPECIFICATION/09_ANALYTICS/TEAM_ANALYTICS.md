# TEAM_ANALYTICS.md

Статус: **Approved** (MVP-009) · Источник: ТЗ §4.13 (Team Dashboard subset), §4.14 (Team KPI) · Реализация: `GET /analytics/team`
Связанные: TEAM_HIERARCHY.md, TEAM_DASHBOARD.md, D-011

## 1. Метрики (на партнёра и по команде)

- `partners_count` — пользователи с CRM-ролью `partner` (owner — все; team_manager — партнёры его команд; analyst — агрегат без ПД).
- На каждого партнёра: `assigned_leads` (назначенные лиды), `consultations` (консультации пользователей с его лидами), `registered_users` (пользователи с `registration_confirmed`).
- `active_partners_metric` — **null**: критерий Active Partner открыт (D-011); Registered ≠ Active Partner (ТЗ §4.7).

## 2. Границы доступа

- team_manager — только партнёры его управляемых команд (D-018 interim-семантика скоупов распространена на аналитику).
- analyst — агрегированные числа без перечня партнёров с ПД? — НЕТ: /analytics/team возвращает user_id партнёров (не ПД-контактные поля). Осознанное решение MVP-009; при споре — DECISION_LOG.

## 3. Отложено

- Динамика команды, скорость обработки лидов (Response Time), задачи/просрочки — с Tasks-модулем.
- Зарегистрированный ≠ работающий: критерий Active Partner — D-011.

## 4. Инварианты

- Компенсационная структура MWR Life НЕ отражается в метриках (ТЗ §9.2: четыре разных понятия).
