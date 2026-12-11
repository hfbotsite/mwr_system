# API_SPECIFICATION.md

Статус: **Approved** (MVP-007) · Источник: ТЗ §5.4 · Фактическая реализация: `backend/app/api/v1/*` (prefix `/api/v1`)
Формат: группа | метод | путь | permission | скоуп/примечания. Детальные схемы — pydantic-модели в `backend/app/schemas/`; ошибки — коды 401/403/404/405/409/422/500 как описано в §4.8 права.

## 1. Auth (`auth.py`, MVP-001b)

| Метод | Путь | Доступ | Примечания |
|---|---|---|---|
| POST | `/auth/login` | публично (email+password) | единый 401 без перечисления аккаунтов; dummy-верификация против timing; неактивный пользователь → 401; PBKDF2-SHA256 600k в threadpool |
| POST | `/auth/logout` | Bearer-сессия | revoke текущей сессии |
| GET | `/auth/me` | Bearer-сессия | {user, roles, permissions} |

## 2. Mini App auth (`miniapp.py`, MVP-006)

| Метод | Путь | Доступ | Примечания |
|---|---|---|---|
| POST | `/miniapp/auth` | публично (Telegram initData) | серверная HMAC-проверка (WebAppData), hex-валидация, TTL auth_date + clock-skew guard, 503 при пустом BOT_TOKEN; find-or-create пользователя; выдача Bearer-сессии; аккаунт не в `active` (D-030) → 401 с тем же detail |

## 3. Self-service `/me/*` (principal-based; пользователь — только себя, чужой user_id → 403; сервис — явный `user_id`, иначе 422)

| Метод | Путь | Доступ | Примечания |
|---|---|---|---|
| GET | `/me/profile` | principal | профиль + intents + consents + сводка регистрации |
| PATCH | `/me` | principal | locale (ru/en), country_code (справочник, не disabled) |
| GET / POST | `/me/intents` | principal | self-declaration намерения, source='mini_app' |
| GET | `/me/registration` | principal | сводка дат ТЗ §4.6 (MVP-003 сервис) |
| POST | `/me/consultations` | principal | фиксация консультации (append-only) |
| GET / POST | `/me/consents` | principal | согласия append-only; отзыв (granted=false) — всегда; согласие отсутствует ≠ согласие |
| GET | `/me/countries` | principal | только approved_for_promotion (выбор страны Mini App) |

## 4. Roles & Users (Web Admin)

| Метод | Путь | Permission | Скоуп/примечания |
|---|---|---|---|
| GET | `/roles` | roles:read | справочник ролей |
| POST | `/roles` | roles:assign (owner) | создать роль — группу или системную (`is_system`): code (латиница), name_ru, name_en, permissions; неизвестные права → 422; дубль кода → 409 (D-032) |
| PATCH | `/roles/{code}` | roles:assign (owner) | изменить имена и набор прав роли (D-032); неизвестные права → 422; роль `owner` не может потерять имеющееся право → 409; не найдена → 404 |
| DELETE | `/roles/{code}` | roles:assign (owner) | удалить роль, не назначённую пользователям; назначена → 409; `owner` → 409 (D-032) |
| GET | `/permissions` | roles:read | справочник permission-кодов |
| POST | `/users` | users:write | создание пользователя (+telegram_account, роли, интересы); дубли → 409 |
| GET | `/users` | users:read | **список со скоупом D-018 interim**: owner — все, TM — пользователи его команд; search/limit(≤200)/offset/country/locale; total+items; ?verification_status=<статус> — фильтр по последней записи верификации пользователя (неизвестный статус → 422; D-038); строки содержат `teams` (текущие членства в командах: team_id/name/team_role; D-039) |
| GET | `/users/{id}` | users:read | скоуп D-018 (TM — только свои команды) |
| GET | `/users/{id}/full` | users:read | карточка: профиль+роли+intents+сводка регистрации+consents |
| POST | `/users/{id}/roles` | roles:assign (owner) | назначить роль; дубль 409; неизвестный код 422 |
| DELETE | `/users/{id}/roles/{role_code}` | roles:assign (owner) | снять роль; guard «нельзя снять свою owner-роль» → 422; не назначена → 404 |
| PATCH | `/users/{id}/status` | users:write (owner) | статус аккаунта `active` / `blocked` / `archived` (D-030); неизвестное значение → 422; свой аккаунт не-active → 422; не-owner — скоуп D-018 (403); не найден → 404 |
| GET | `/users/{id}/notifications` | notifications:send + scope | история отправок |

## 5. Teams / Leads / Funnels / Registration / Mentors (MVP-002–003; скоупы — access.py)

| Метод | Путь | Permission | Скоуп/примечания |
|---|---|---|---|
| POST | `/teams` | teams:manage | owner_user_id = создатель (сервис — из тела) |
| GET | `/teams`, `/teams/{id}` | teams:read | owner — все; TM — управляемые; остальные — membership |
| GET | `/teams/overview` | teams:read | Рабочая панель команд (D-040): руководитель, состав с team_role и счётчики участника (персональные лиды; доставленные публикации 30 дн.; просроченные задачи + дата самой ранней). Скоуп как у `/teams`; объявлен ПЕРЕД `/teams/{team_id}` (порядок маршрутов) |
| POST | `/teams/{id}/members` | teams:manage | владелец команды или owner; дубль 409 |
| POST | `/leads` | leads:create | personal → assigned_user_id обязателен (422) и роль partner/sales_manager/owner (D-072); central — в пул |
| GET | `/leads` | leads:read | скоуп: owner все; TM — команда; partner/SM — назначенные; ?type=; строки содержат `user_name` / `assigned_user_name` (имена как на «Пользователи и группы», email-шаг — только users:read; D-041) и `assigned_user_teams`; а также `stage_code`/`stage_name_ru` — текущая стадия воронки CUSTOMER связанного пользователя (D-042); а также `source`/`source_campaign` (последнее касание персоны, D-043) и `qualified`/`qualification_basis` (временный критерий D-036 — любое зафиксированное намерение) |
| POST | `/leads/{id}/assign` | leads:assign | только central (personal → 422); assignee — partner/SM/owner (D-072); TM — в пределах команды |
| POST | `/leads/{id}/to-pool` | leads:assign | Возврат personal-лида в central-пул (D-042 B8): type=central, назначение очищается; central → 422 |
| DELETE | `/leads/{id}` | leads:delete | Удаление записи лида без восстановления (D-071) → 204. Область действия как у списка лидов: owner — любой лид, team_manager — лиды своих команд; вне области и для несуществующего — 404. Сервисный ключ → 403. Данные человека не затрагиваются |
| POST | `/leads/bulk-delete` | leads:delete | Удаление выбранных лидов одним действием (D-073) → 200 `{deleted, missing}`; тело `{ids}` (1–1000, иначе 422). Область действия и запрет сервисного ключа — как у `DELETE /leads/{id}` |
| POST | `/content/publications/{id}/resend` | content:publish | Повторная отправка доставленного (published) поста (D-045): новая append-only публикация approved с теми же материалом/каналом/CTA; текст должен совпадать с отпечатком согласованного текста `approved_text_hash` (заголовок + текст + CTA, D-048): изменился после согласования → 422, клон не создаётся; строка без отпечатка → жёсткие гейты на актуальном тексте (D-047); не published → 422; unknown → 404 |
| GET | `/funnels/{type}/stages` | funnel:read | справочник 10 customer + 9 partner |
| POST | `/users/{id}/funnel/{type}/stages` | funnel:write + scope | append-only стадия (недействительная → 422) |
| GET | `/users/{id}/funnel/{type}` | funnel:read + scope | история стадий |
| POST | `/users/{id}/registration/status` | registrations:verify + scope | 7 статусов; referral_link только при link_sent |
| GET | `/users/{id}/registration[/history]` | registrations:read + scope | сводка дат ТЗ §4.6 / история |
| POST / GET | `/users/{id}/consultations` | funnel:write / read + scope | фиксация факта консультации |
| POST | `/users/{id}/mentor` | teams:manage + scope | цель — роль partner; сам себе → 422; ≤1 открытая запись (частичный UNIQUE → 409) |
| GET | `/users/{id}/mentors` | teams:read + scope | история назначений |

## 6. Countries / Links / Notifications / Intents (MVP-004–005)

| Метод | Путь | Permission | Скоуп/примечания |
|---|---|---|---|
| GET | `/countries` | countries:read | ?promotion_status= |
| POST / PATCH | `/countries[/{id}]` | countries:manage | только owner; null в non-nullable → 422 |
| POST | `/links` | links:manage | D-015; referrer_type=partner требует partner-роль цели; partner/SM — только себя (MVP-004a) |
| GET | `/links` | links:manage | partner/SM — только свои; ?source= |
| PATCH | `/links/{id}` | links:manage | только is_active; чужая → 403 |
| POST | `/notifications/send` | notifications:send + scope | outbox (pending → бот доставляет) |
| GET | `/intents` | любой авторизованный | справочник 5 намерений |
| GET | `/users/{id}/intents` | funnel:read + scope | + last_ai_review |

## 7. Admin (MVP-007)

| Метод | Путь | Permission | Скоуп/примечания |
|---|---|---|---|
| GET | `/admin/stats` | users:read + leads:read | Счётчики дашборда; скоуп owner=глобально / TM=команды; ?period=0|7|30 (иное → 422) действует на users_new / consultations_new / bot_returns; поля: users_total, users_new, leads_personal/central(+unassigned — только owner), teams_total, share_links_active, bot_returns, consultations_total/new/pending (awaiting_confirmation); побочный эффект (D-038): central-пул>0 создаёт авто-задачу владельцу |

## 8. Health

| Метод | Путь | Доступ | Примечания |
|---|---|---|---|
| GET | `/health` | публично | liveness |

## 9. Content Intelligence (`content.py`, MVP-008; permission: content:read / content:manage / content:publish)

| Метод | Путь | Permission | Примечания |
|---|---|---|---|
| GET | `/content/sources` | content:read | реестр источников (изначально пуст, D-009) |
| POST / PATCH | `/content/sources[/{id}]` | content:manage | создание; PATCH — name/is_active (name null → 422) |
| POST | `/content/pipeline/ingest` | content:manage | fetch+dedupe активных rss-источников (fetcher инъекцией) |
| GET / POST | `/content/items[/{id}]` | content:read / manage | ручные материалы; дубли external_url → 409 |
| POST | `/content/items/{id}/classify` | content:manage | детерминированная классификация + журнал ai_results |
| GET / POST | `/content/items/{id}/translations` | content:read / manage | ручные переводы (upsert по языку) |
| GET | `/media/assets` | content:read | реестр медиа-прав (?content_item_id=) |
| POST | `/content/items/{id}/media` | content:manage | регистрация медиа (rights_status по умолчанию unknown) |
| PATCH | `/media/{id}` | content:manage | статус прав (unknown/confirmed/denied) |
| GET / POST | `/content/channels` | content:read / manage | каналы доставки (telegram RU/EN) |
| GET | `/content/scheduler/tasks` | get_principal + скоуп D-034 | задачи органайзера: content:read — все; остальные — порученные им / их ролям / созданные ими (руководитель — командные); фильтр `from`/`to` (YYYY-MM-DD) |
| GET | `/content/scheduler/tasks/summary` | get_principal + скоуп D-034 | счётчики дашборда: мои (напрямую/через роль) и подчиненных (managed teams) не-done задачи — сегодня/просрочено; has_subordinates |
| POST | `/content/scheduler/tasks` | get_principal + правила D-034 | создать: content:manage — любому пользователю/роли; teams:manage — участникам команд; остальные — себе; неизвестный канал/исполнитель → 422 |
| PATCH | `/content/scheduler/tasks/{id}` | get_principal + правила D-034 | частичное обновление: content:manage — всё; автор — своё (исполнителя менять нельзя); руководитель — в скоупе; исполнитель — только «выполнено»; не найдена → 404 |
| DELETE | `/content/scheduler/tasks/{id}` | content:manage или автор | удалить задачу; иначе 403; не найдена → 404 |
| POST | `/content/publications` | content:publish | 3 режима + гейты: auto→approved/blocked; conditional, manual_review→pending; hard-блок (income claims, отсутствие приписки) → blocked; необязательный `cta_text` (≤120, пустое/пробельное значение игнорируется) — создаёт кампанскую ShareLink (D-035 Этап C); CTA сканируется гейтами income-claims и окном фото-подписи (несоответствие → blocked, включая manual_review) |
| GET | `/content/publications` | content:read | ?status=, пагинация; ответ содержит `cta_text` и `cta_returns` (touch events кампанской ссылки); для pending-публикаций `blocked_reason` дополнен кодом причины, по которой согласование будет отклонено (D-049), если она есть |
| POST | `/content/publications/{id}/approve` , `/reject` | content:publish | только pending (иначе 404); `approve` отклоняется (422 с объяснением на русском), когда пост заведомо не доставится, публикация остаётся pending (D-049): под фото приписка не помещается в окно подписи (1024 знака в UTF-16 вместе с заголовком и строкой CTA); в тексте нет обязательной приписки; текстовый пост длиннее окна сообщения (~4000 знаков) без приписки в нём. Проверка — по отправляемому тексту (перевод, если он есть; строка CTA учитывается). При согласовании фиксируется отпечаток текста (D-048) |
| DELETE | `/consultations/{id}` | funnel:write | Удалить запись о консультации безвозвратно (D-056); в рамках доступа к пользователю; ответ `{deleted: id}`; unknown → 404 |
| GET | `/consultations` | leads:read | Очередь консультаций (D-052): `?status=new|handled`, пагинация; в рамках области видимости лидов пользователя; ответ `{total, items}` — кто (имя, Telegram), язык и страна, интересы из бота, дата, статус, заметка |
| PATCH | `/consultations/{id}` | funnel:write | Отметить консультацию обработанной или вернуть в новые, добавить заметку (D-052): `{status: new\|handled, note?}`; иной статус → 422; unknown → 404 |
| PATCH | `/consultations/{id}` | funnel:write | **D-067:** статус «handled» принимается только вместе с результатом консультации (`outcome`: `presentation` / `come_back_later` / `in_progress` / `payment` / `team_member` — в запросе или уже сохранённым), иначе 422; возврат в «new» очищает результат |
| DELETE | `/content/publications/{id}` | content:publish | **Удалить пост (D-050)**: стирает материал этой публикации со ВСЕМИ его публикациями (любого статуса, включая approved и published), переводами, медиа (записи и файлы) и кампанскими ссылками публикаций без касаний и расходов; ссылка с касаниями или расходами деактивируется. Сообщения в Telegram не удаляются. Ответ `{deleted: item_id, publication_ids: [...]}`; unknown → 404. Эндпоинт `/retry` удалён (D-050) |
| DELETE | `/content/items/{id}` | content:manage | То же самое по id материала (D-050): работает и при наличии публикаций. Ответ `{deleted: item_id, publication_ids: [...]}`; unknown → 404 |
| POST | `/content/publications/{id}/deliver` | content:publish | Немедленная доставка ОДНОЙ approved-публикации из API (мимо бот-поллера); требует `BOT_TOKEN` (иначе 503); не approved → 404; ответ `{outcome: {delivered, failed}, status}` — `status` = фактический статус строки после попытки: `published` / `failed` / `blocked` (текст изменился после согласования, D-048; кампанская ссылка деактивируется, если по ней нет доставленной публикации) / `approved` (попытка не выполнялась — например, текущее время вне окна канала) |
| POST | `/content/generate` | content:manage | AI-генерация черновика поста (заголовок + текст) по свободному промпту; результат не сохраняется — попадает в форму Студии. Заголовок и текст вместе с припиской — не длиннее подписи Telegram (1024 знака в UTF-16; в промпте тексту без приписки отводится 962 знака): при превышении черновик обрезается по границе предложения (без границы — по границе слова с многоточием), приписка остаётся последним абзацем, текст после неё не переносится; черновик без приписки возвращается без изменений (D-049); AI выключен или не настроен → 503; ошибка провайдера → 502 |

Delivery: bot-поллер доставляет `approved` публикации в Telegram-каналы (published/failed).

## 10. Analytics + AI журнал (MVP-009/011; permission: analytics:read, кроме /ai/results — owner)

| Метод | Путь | Permission | Примечания |
|---|---|---|---|
| GET | `/analytics/overview` | analytics:read | пользователи/лиды/верификации/публикации/ссылки; owner global, TM team |
| GET | `/analytics/acquisition` | analytics:read | категории аудитории D-035: Channel Audience (getChatMemberCount по активным каналам; null + telegram_error без BOT_TOKEN), Bot Users, Qualified Leads; агрегаты без ПД |
| GET | `/analytics/content-mix` | analytics:read | Контентная модель канала (D-035 §4): факт vs целевые доли по доставленным публикациям + возвраты по категориям (touch events CTA-ссылок, окно по времени касания); ?language=ru|en, ?days=N (0=всё время, по умолчанию 30); побочный эффект (D-037): отклонения микса создают авто-задачи в Органайзер владельцу |
| GET | `/analytics/funnel/{customer\|partner}` | analytics:read | cumulative reach + current_stage distribution (TM-скоуп) |
| GET | `/analytics/campaigns` | analytics:read | Performance Feedback по ссылкам: touches/leads/registered + cost_by_currency/cpc/cpl (D-013 interim — по валютам без пересчёта); TM — только ссылки своих команд |
| GET | `/analytics/team` | analytics:read | метрики на партнёра (assigned_leads/consultations/registered); Active Partner — null (D-011) |
| GET | `/analytics/retention` | analytics:read | верификации по статусам + churn_by_reason |
| GET | `/analytics/audience` | analytics:read | сегментация: страны/языки/намерения/статусы/funnel reach |

## 11. AI журнал (MVP-005/011)

| Метод | Путь | Permission | Примечания |
|---|---|---|---|
| GET | `/ai/stats` | analytics:read | агрегат (задачи/модели/review) — БЕЗ input_text (PII) |
| GET | `/ai/results` | users:read + owner role | детальный журнал С input_text — owner-only (ACCESS_CONTROL §4) |

## 12. Content expenses (MVP-010)

| Метод | Путь | Permission | Примечания |
|---|---|---|---|
| GET | `/content/expenses` | content:read | ?share_link_id=; append-only факты |
| POST | `/content/expenses` | content:manage | share_link обязателен (404), amount > 0 (422) |
