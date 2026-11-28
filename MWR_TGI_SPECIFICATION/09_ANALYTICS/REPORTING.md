# REPORTING.md

Статус: **Approved** (MVP-009, JSON-отчётность) · Источник: ТЗ §4.14 · Реализация: эндпоинты `app/api/v1/analytics.py` (overview / funnel / campaigns / team / retention) + UI Reports в Web Admin
Связанные: KPI_DICTIONARY.md, BUSINESS_OBJECTIVES.md

## 1. Принципы (ТЗ §4.14)

- Отчёты обязаны разделять **подтверждённые факты / расчётные показатели / AI-гипотезы**. MVP-009 отдаёт только факты из БД; AI-гипотезы живут в `ai_results` и в отчёты не попадают.
- null = «данных нет» (например cost/CPC), никогда «0».
- Доступ: analytics:read (owner / team_manager / analyst); скоупы — см. эндпоинты.

## 2. Реализованные отчёты

- Overview (пользователи/лиды/верификации/публикации/ссылки) — глобально или по команде TM.
- Funnel distribution (customer/partner, cumulative reach).
- Campaign Performance Feedback (по share links; расходы — будущая сущность).
- Team metrics (на партнёра; Active Partner — D-011).
- Retention snapshot.

## 3. Отложено

- Экспорт CSV/PDF; отчёты по кампаниям с расходами; AI-гипотезы в отчётах (после D-008, с обязательной маркировкой); время в стадиях.
