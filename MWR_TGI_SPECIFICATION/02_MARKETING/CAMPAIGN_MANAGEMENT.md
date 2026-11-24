# CAMPAIGN_MANAGEMENT.md

Статус: **Approved** (MVP-010/012: расходы + feedback по ссылкам) · Источник: ТЗ §4.3 (Paid), §4.14 · Реализация: `share_links` + `campaign_expenses` + `/analytics/campaigns`
Связанные: TRAFFIC_SOURCES.md, CAMPAIGN_ANALYTICS.md, D-013, MEDIA_LIBRARY.md

## 1. Учёт расходов (реализовано MVP-010)

- `campaign_expenses`: append-only факты на share_link — amount Numeric(12,2), currency ISO-3, expense_date, note. D-013 interim: исходная валюта as-is, агрегация группирует по валютам без пересчёта; финальная валюта/курсы — решение владельца (D-013 Open).
- Создание/просмотр — content:manage/content:read; нет PATCH/DELETE (финансовые факты не редактируются; исправления — новая запись).

## 2. Эффективность (реализовано MVP-009/010)

- На ссылку: touches → leads → registered_users; cost_by_currency; CPC/CPL по валютам при положительном знаменателе.
- Ограничения: показы постов Telegram недоступны (ТЗ §4.5); attribution работает для касаний с Telegram-пользователем.

## 3. Отложено

- Креативы/Ad Groups как отдельные сущности; расходы не-ссылочного уровня; API рекламных платформ; ROI (нужны достоверные доходы).
