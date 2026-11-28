# CRM_SPECIFICATION.md

Статус: **Approved** (MVP-001…011 — реализованная спецификация) · Источник: ТЗ §4.8, §5.3 · Реализация: `app/models/{identity,crm,registration,audience,content,security}.py`, ERD.md
Связанные: LEAD_MANAGEMENT.md, TEAM_HIERARCHY.md, REGISTRATION_VERIFICATION.md, ERD.md

## 1. Сущности CRM (реализованные, ERD.md §2)

- **Identity**: users (+email/password/display_name/locale/country/status), telegram_accounts (UNIQUE telegram_user_id), roles/permissions/user_roles/role_permissions (RBAC v7), sessions (sha256, TTL, revoke), interests/user_interests.
- **CRM**: leads (personal/central, assigned_user_id, created_by), teams/team_memberships (manager/partner).
- **Funnels**: funnel_stages (10+9), user_funnel_stage_history (append-only).
- **Registration**: registration_verifications (7 статусов append-only), consultations, mentor_assignments (≤1 открытая — partial unique).
- **Audience**: intents (5), user_intents (UNIQUE user+intent), ai_results (журнал ТЗ §4.12).
- **Security**: consents (append-only) + consent_types; sessions.

## 2. Инварианты

- Один человек — одна запись; несколько ролей/интересов/намерений; Customer↔Partner без дублей.
- Append-only: истории стадий/верификаций/консультаций/согласий/публикаций.
- Разделение ПД/CRM/аналитики — DATABASE_DESIGN §1.2.

## 3. Контракты, важные для разработчика

- Service principal: полный доступ, акторы NULL; пользователь — только себя (/me/*), чужой user_id → 403 до 404.
- Lead↔User identity-resolution — ERD п.1 (будущая задача).
