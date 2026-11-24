# TEAM_GROWTH.md

Статус: **Approved** (MVP-012) · Источник: ТЗ §2.3, §4.8, §4.13 (Team Dashboard) · Реализация: `teams`/`team_memberships` (MVP-002), `/analytics/team` (MVP-009)
Связанные: TEAM_HIERARCHY.md, LEAD_DISTRIBUTION.md, ADMIN_PANEL.md §Team Dashboard

## 1. Контур

Team Structure → Lead Distribution → Partner Activity → Customer Growth → Team Analytics → Development.

Иерархия доступа (MVP-002): Owner → Team Manager → Partners; логическая модель доступа, НЕ структура компенсаций MWR Life (ТЗ §9.2).

## 2. Метрики команды (реализованы, MVP-009)

`GET /analytics/team` (analytics:read): partners_count; на партнёра — assigned_leads / consultations / registered_users. team_manager — только его команды (D-018 interim). Active Partner — null (D-011).

## 3. Отложено

- Response Time, Customer Growth per Partner динамика, задачи/просрочки — с Tasks-модулем; пул лидов TM (распределение нераспределённых Central) — ручное в MVP-002+.
