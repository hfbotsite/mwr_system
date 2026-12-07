# DEEP_LINKS.md

> **Статус:** **Approved** (MVP-004 — формат ссылки и правила лидов реализованы и покрыты тестами)
> **Источник:** ТЗ §4.3, §4.5, §7.1 · решения владельца D-015 / D-015a
> **Реализация:** `backend/app/api/v1/links.py` (POST/GET/PATCH `/links`, `links:manage`), `backend/app/models/marketing.py` (`ShareLink`, `TouchEvent`), `backend/app/bot/services.py` (обработка payload)
> **Связанные:** `../02_MARKETING/ATTRIBUTION_MODEL.md` (§3 — формат кода), ROUTER_BOT_SPEC.md, CHANNELS_SPEC.md, `../05_CRM_AND_TEAM/LEAD_MANAGEMENT.md`

## 1. Формат ссылки

```
https://t.me/{BOT_USERNAME}?start={code}
```

- `BOT_USERNAME` — публичный юзернейм Router Bot'а (Settings `BOT_USERNAME`, по умолчанию `wti_travel_bot` — единый бот каналов `@wti_ru` и `@wti_en`, D-046).
- `code` — генерируемый непрозрачный идентификатор строки `share_links`: **10 символов** из алфавита без неоднозначных знаков `abcdefghjkmnpqrstuvwxyz23456789` (без `0/o`, `1/l/i`), криптогенерация `secrets`, уникальность через retry на коллизии. Пример: `https://t.me/wti_travel_bot?start=k7m2xq9p4r`.
- Действительны только **активные** ссылки (`is_active=true`); отозванная ссылка обрабатывается ботом как direct (без ошибки пользователю).
- Во внешних сетях (каналы, Instagram и т.д.) ссылка публикуется как есть — Telegram сам передаёт payload `?start=<code>` боту достоверно; UTM-параметры для веб-посадок — будущая задача (за пределами MVP-004).

## 2. Что кодирует ссылка (уровни атрибуции, D-015)

Строка `share_links` создаётся через `POST /api/v1/links` (`links:manage`) и хранит:

| Поле | Смысл |
|---|---|
| `source` | канал: `instagram` / `facebook` / `tiktok` / `youtube` / `telegram` / `seo` / `forum` / `other` |
| `campaign`, `ad_group`, `creative` | параметры кампании (ТЗ §4.3) |
| `language` | язык аудитории ссылки (определяет язык нового пользователя в боте) |
| `destination_funnel` | `customer` / `partner` / NULL |
| `referrer_type` | `partner` / `user` / `system` (D-015, уровень «распространитель») |
| `referrer_user_id` | внутренний ID распространителя (для `partner` — обязателен и должен иметь роль partner, иначе 422) |
| `referrer_handle` | публичный юзернейм соцсети (если передан) |
| `post` | идентификатор публикации |
| `is_active` | отзыв ссылки (soft-deactivate: `PATCH /links/{id}` `{is_active:false}`) |
| `created_by` | кто создал ссылку (NULL для сервисного principal) |

Поля кампании после создания **неизменяемы** — записанные touch events должны оставаться интерпретируемыми; меняется только `is_active`.

## 3. Обработка кода ботом

1. `/start <code>` → поиск активной ссылки по `code`.
2. Валидная → `touch_events` (denormalized source/campaign/creative/language/post/referrer + telegram_user_id/user_id/raw_payload) — фиксируется **всегда** (и для существующего пользователя).
3. Неизвестный/неактивный код → пользователь как direct, без ошибок.
4. Лид — только для **нового** пользователя: partner → Personal (`assigned_user_id`=referrer); user/system → Central (referrer — факт в touch event); direct → без лида (D-015a, ТЗ §4.8).

## 4. Скоупы управления ссылками (`links:manage`: owner / team_manager / partner / sales_manager)

- `GET /links` — owner/TM видят все; partner/sales_manager — только созданные ими (`created_by`); фильтр `?source=`.
- `PATCH /links/{id}` — partner только свою ссылку (чужая → 403).
- `POST /links` от имени партнёра: `referrer_type='partner'` + его `referrer_user_id` → Personal-лиды идут партнёру.

## 5. Примеры

| Сценарий | Параметры | Результат при /start |
|---|---|---|
| Партнёр публикует stories | `source=instagram`, `campaign=spring_launch`, `ad_group=stories`, `creative=v2`, `language=ru`, `referrer_type=partner`, `referrer_user_id=42` | новый пользователь → **Personal** лид партнёра #42, touch с полной цепочкой |
| Канал RU (вне системы) | `source=telegram`, `campaign=channel_ru`, `post=post_131`, `referrer_type=system`, `language=ru` | новый пользователь → **Central** пул, язык ru |
| Пользователь делится материалом | `source=tiktok`, `referrer_type=user`, `referrer_user_id=101`, `referrer_handle=@travelfan` | новый пользователь → **Central**, referrer сохранён как факт (D-015a) |
| Отзыв ссылки | `PATCH /links/{id} {is_active:false}` | последующие `/start <code>` → direct (touch не создаётся) |
