# ERD.md

Статус: **Approved** (MVP-007) · Источник: миграции 0001–0011 (`backend/alembic/versions/`) — документ отражает фактическую схему
Связанные: DATABASE_DESIGN.md (логическая модель), API_SPECIFICATION.md

## 1. Диаграмма связей

```mermaid
erDiagram
    users ||--o{ telegram_accounts : "user_id"
    users ||--o{ user_roles : ""
    roles ||--o{ user_roles : ""
    roles ||--o{ role_permissions : ""
    permissions ||--o{ role_permissions : ""
    users ||--o{ user_interests : ""
    interests ||--o{ user_interests : ""
    users ||--o{ user_intents : ""
    intents ||--o{ user_intents : ""
    users ||--o{ sessions : ""
    users ||--o{ consents : ""
    consent_types ||--o{ consents : ""
    users ||--o{ leads : "user_id (nullable, RESTRICT)"
    users ||--o{ leads : "assigned_user_id (nullable)"
    users ||--o{ leads : "created_by (SET NULL)"
    users ||--o{ teams : "owner_user_id (nullable)"
    teams ||--o{ team_memberships : ""
    users ||--o{ team_memberships : ""
    users ||--o{ user_funnel_stage_history : "RESTRICT"
    users ||--o{ registration_verifications : "RESTRICT"
    users ||--o{ consultations : "RESTRICT"
    users ||--o{ mentor_assignments : "user_id (RESTRICT)"
    users ||--o{ mentor_assignments : "mentor_user_id (RESTRICT)"
    users ||--o{ notifications : "RESTRICT"
    users ||--o{ ai_results : "SET NULL"
    users ||--o{ touch_events : "SET NULL"
    users ||--o{ share_links : "created_by / referrer_user_id (SET NULL)"
    share_links ||--o{ touch_events : "share_link_id"
```

## 2. Таблицы по областям (ТЗ §5.3)

Все PK — `id Integer` (BigInteger на PostgreSQL), таймстампы `DateTime(timezone=True)` c `CURRENT_TIMESTAMP`. Миграции: 0001 identity → 0002 seed → 0003 auth → 0004 crm → 0005 registration → 0006 mentor unique → 0007 geo/marketing/operations → 0008 touch index → 0009 intents → 0010 consents → 0011 roles:assign → 0012 content → 0013 analytics → 0014 campaign_expenses → 0015 publish windows → 0016 world countries → 0017 tokens_used → 0018 scheduler_tasks.

| Область | Таблица | Ключевые поля | Уникальность / индексы |
|---|---|---|---|
| Identity | `users` | email, password_hash, display_name, locale, country_code, status(active/blocked/archived — D-030) | `uq_users_email`; PK |
| Identity | `telegram_accounts` | user_id FK RESTRICT, telegram_user_id, username, first/last_name, language_code, is_primary, authenticated_at | `uq_tg_accounts_tg_user_id`; `ix_tg_accounts_user` |
| Identity | `roles` / `permissions` | code, name_en/name_ru, is_system | `uq_roles_code` / `uq_permissions_code` |
| Identity | `role_permissions` | role_id, permission_id (M2M) | PK(role,permission); `ix_role_permissions_permission` |
| Identity | `user_roles` | user_id, role_id, assigned_at, assigned_by (SET NULL) | PK(user,role) |
| Identity | `interests` / `user_interests` | code; user_id, interest_id, source(bot/mini_app/admin) | `uq_interests_code`; PK(user,interest) |
| Security | `sessions` | user_id RESTRICT, token_hash (sha256), expires_at, revoked_at, user_agent | `uq_sessions_token_hash`; `ix_sessions_user` |
| Security | `consent_types` / `consents` | code; user_id RESTRICT, consent_type_code RESTRICT, granted, source | `uq_consent_types_code`; `ix_consents_user_type` |
| Geography | `countries` | code (ISO alpha-2), name_en/ru, supported_languages, mwr_availability, promotion_status, market_priority, legal_restrictions, advertising_status, notes | `uq_countries_code` |
| Marketing | `share_links` | code, source, campaign, ad_group, creative, language, destination_funnel, referrer_type, referrer_user_id, referrer_handle, post, is_active, created_by | `uq_share_links_code`; `ix_share_links_referrer_user` |
| Analytics | `touch_events` | share_link_id, telegram_user_id, user_id, raw_payload, денормализованная атрибуция | `ix_touch_events_share_link/user/telegram_user/created` |
| Audience | `intents` / `user_intents` | code; user_id, intent_id, source(bot/admin/ai/mini_app), confidence | `uq_intents_code`; `uq_user_intents_pair` |
| Audience | `ai_results` | task_type, user_id, input_text(≤1000), output_json(≤500), model(≤120), confidence, duration_ms, blocked_reason, review_status | `ix_ai_results_task_created` |
| CRM | `leads` | type(personal/central), user_id (nullable), assigned_user_id (nullable), assigned_at, created_by | `ix_leads_user`, `ix_leads_assigned_user` |
| Team | `teams` / `team_memberships` | name, owner_user_id; team_role(manager/partner), joined_at | `ix_teams_owner_user`; `uq_team_memberships_team_user` |
| Funnels | `funnel_stages` / `user_funnel_stage_history` | funnel_type+code+position; user_id, stage_code, entered_at, note, changed_by | `uq_funnel_stages_type_code`; `ix_ufsh_user`, `ix_ufsh_user_funnel` |
| Registration | `registration_verifications` | user_id, status(7), referral_link, note, changed_by | `ix_reg_verif_user` |
| Registration | `consultations` | user_id, consultation_date, summary, note, created_by | `ix_consultations_user` |
| Registration | `mentor_assignments` | user_id, mentor_user_id, assigned_by, assigned_at, ended_at, end_note | `ix_mentor_assignments_user/mentor`; `uq_mentor_open_per_user` (partial, ended_at IS NULL) |
| Operations | `notifications` | user_id RESTRICT, text, status(pending/sent/failed), error, sent_at | `ix_notifications_user` |

## 3. Правила целостности

- Append-only таблицы (без UPDATE/DELETE в API): `user_funnel_stage_history`, `registration_verifications`, `consultations`, `consents`; `mentor_assignments` — закрытие предыдущей записи (`ended_at`) только при переназначении; частичный уникальный индекс `uq_mentor_open_per_user` гарантирует ≤1 открытую запись на пользователя.
- Атрибуты акторов (`created_by`/`changed_by`/`assigned_by`) — `SET NULL` (решение о soft-delete пользователей — DECISION_LOG тех.п.12); субъекты (`user_id`, `mentor_user_id`) — `RESTRICT`.
- Единая идентификация: один человек — одна запись `users`; Telegram-аккаунты (UNIQUE `telegram_user_id`) и сессии привязаны к ней; конвертация лида — identity-resolution по `telegram_account_id` (дальнейшая задача, nullable `leads.user_id`).
- Содержание «Content»/«Publishing» групп (media_assets, publication_records) — модули Content Intelligence (MVP-008+); сущности Share Links/Referrers/Touch Events реализованы (D-015).

## 4. Content Intelligence (MVP-008)

```mermaid
erDiagram
    content_sources ||--o{ content_items : "source_id (SET NULL)"
    users ||--o{ content_sources : "created_by"
    content_items ||--o{ media_assets : "SET NULL"
    content_items ||--o{ content_translations : "RESTRICT"
    content_items ||--o{ content_publications : "RESTRICT"
    content_translations ||--o{ content_publications : "SET NULL"
    publishing_channels ||--o{ content_publications : "RESTRICT"
    users ||--o{ content_publications : "created_by"
```

| Таблица | Ключевые поля | Уникальность / индексы |
|---|---|---|
| `content_sources` | code, name, kind(rss/manual), url, language, is_active, created_by | `uq_content_sources_code` |
| `content_items` | source_id, external_url, title, body_text, language, topic, audience, status(discovered→classified→draft→approved/published/rejected), original_published_at | `uq_content_items_external_url`; ix source/status |
| `media_assets` | content_item_id, file_key, rights_status(unknown/confirmed/denied), rights_note | `ix_media_assets_item` |
| `content_translations` | content_item_id RESTRICT, language, title, body_text, status(draft/ready) | `uq_content_translations_item_lang` |
| `publishing_channels` | code, kind(telegram), chat_id, language, is_active | `uq_publishing_channels_code` |
| `campaign_expenses` (MVP-010) | share_link_id RESTRICT, amount Numeric(12,2), currency ISO-3, expense_date, note; append-only (без PATCH/DELETE) | `ix_campaign_exp_link`, `ix_campaign_exp_date` |
| `scheduler_tasks` (D-033) | title, note, task_date, channel_id SET NULL, is_done, created_by SET NULL; планировочные данные — удаление разрешено | `ix_scheduler_tasks_date` |
| `content_publications` | content_item_id RESTRICT, translation_id, channel_id RESTRICT, mode(auto/conditional/manual_review), status(pending/approved/published/blocked/failed/rejected), blocked_reason, published_message_id | ix item/status |

Комплаенс-гейты публикации (PUBLICATION_GATES.md): income-claims → только Manual Review; отсутствие приписки → только Manual Review; медиа без подтверждённых прав → блок Auto. Delivery — bot-поллер (`process_pending_publications`, skip_locked). Регистр источников изначально ПУСТ (D-009).
