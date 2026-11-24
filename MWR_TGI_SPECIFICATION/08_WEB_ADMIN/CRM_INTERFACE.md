# CRM_INTERFACE.md

Статус: **Approved** (MVP-007 — карточка пользователя) · Источник: ТЗ §4.13 (Leads CRM/Customers) · Реализация: `frontend/admin` /users + /users/[id]
Связанные: ADMIN_PANEL.md, TEAM_DASHBOARD.md, REGISTRATION_VERIFICATION.md

## 1. Карточка пользователя (реализовано MVP-007)

- Список: поиск (email/имя), пагинация, статус/страна/locale; скоуп D-018 interim (TM — только команда).
- Карточка (`GET /users/{id}/full`): профиль + Telegram-аккаунты + роли (assign/revoke — roles:assign, self-owner-guard) + намерения + сводка регистрации (статус/даты/loss_reasons) + согласия.

## 2. Отложено

- Редактирование профиля (users:write PATCH), блокировка/разблокировка, история изменений ролей, экспорт.
