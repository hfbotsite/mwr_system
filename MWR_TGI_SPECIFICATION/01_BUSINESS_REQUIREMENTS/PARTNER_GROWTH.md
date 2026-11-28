# PARTNER_GROWTH.md

Статус: **Approved** (MVP-012) · Источник: ТЗ §2.2, §4.7 · Реализация: `funnel_stages` (partner, 9 стадий), `consultations`, `mentor_assignments`
Связанные: BUSINESS_REQUIREMENTS §3, TEAM_HIERARCHY.md, INCOME_CLAIMS.md, D-011

## 1. Воронка (9 стадий, ТЗ §4.7)

Income Interested → Business Interested → Qualified Partner Lead → Consultation Requested → Business Presentation → Registration Pending → Registered Partner → Partner Onboarding → Active Partner.

Канонические коды — `seed.py::FUNNEL_STAGES` (partner).

## 2. Доп. требования ТЗ §4.7 — статус

- Фиксация консультаций — реализовано (MVP-003 consultations).
- Назначение наставника — реализовано (mentor_assignments, ≤1 открытая запись — MVP-003a).
- Компенсационная модель — только разрешённые материалы (гейты публикаций, D-016).
- Контроль onboarding / история обучения — отложено (onboarding-шаги — отдельная сущность).
- Статистика привлечённых/команды — /analytics/team (MVP-009).

## 3. Registered ≠ Active Partner

Критерий Active Partner не определён (D-011) — стадия пишется вручную ответственным; метрика в /analytics/team — null.

## 4. Инварианты

- Зарегистрированный партнёр ≠ реально работающий (ТЗ §4.7).
- Доходные заявления в материалах — только Manual Review (INCOME_CLAIMS.md).
