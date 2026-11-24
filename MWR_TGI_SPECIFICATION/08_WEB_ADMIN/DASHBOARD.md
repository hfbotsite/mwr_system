# DASHBOARD.md

Статус: **Approved** (MVP-007) · Источник: ТЗ §4.13 (Dashboard), §4.14 (KPI) · Реализация: `GET /api/v1/admin/stats` (`backend/app/api/v1/admin.py`), UI — `frontend/admin/` → Dashboard

## 1. Доступ и скоуп

- Permission-цепочка: `users:read` **и** `leads:read` (403 при отсутствии любой).
- Скоуп: owner (проекта) и сервисный principal — **global**; team_manager — **team** (пользователи и лиды его управляемых команд, D-018 interim). Partner — 403 (разделstaff-only).

## 2. Метрики

| Метрика | Global | Team | Источник данных |
|---|---|---|---|
| `users_total` | все пользователи | пользователи команд TM (memberships + team owner) | `users` |
| `users_new_7d` | созданные за 7 дней | те же, за 7 дней | `users.created_at` |
| `leads_personal` | все Personal-лиды | лиды пользователей/членов команд TM | `leads.type='personal'` |
| `leads_central` | все Central-лиды | Central-лиды, назначенные членам команд TM | `leads.type='central'` |
| `leads_central_unassigned` | размер централизованного пула (не распределено) | `null` — пул глобальный, TM не видит нераспределённые | `leads.assigned_user_id IS NULL` |
| `teams_total` | все команды | команды TM (владение + manager-membership) | `teams` |
| `share_links_active` | активные share links | активные ссылки, созданные членами команд TM | `share_links.is_active` |
| `consultations_total` | все консультации | консультации пользователей команд TM | `consultations` |

## 3. Правила отображения

- В отчётах разделять факты/расчёты/AI-гипотезы (BUSINESS_OBJECTIVES.md) — счётчики Dashboard суть подтверждённые факты из БД.
- Расширение метрик (CAC, Retention, Partner Activation и т.д. — ТЗ §4.14) — с модулями аналитики (MVP-008+); скоуп-правила переносятся 1:1.
- Team Manager видит свои команды; итоговое решение по D-018 (ширина профиля/статистики TM) — за владельцем.
