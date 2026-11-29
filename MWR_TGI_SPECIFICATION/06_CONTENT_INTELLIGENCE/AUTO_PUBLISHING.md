# AUTO_PUBLISHING.md

Статус: **Approved** (MVP-008) · Источник: ТЗ §4.11 (Auto Publishing, 3 режима), §4.15 · Реализация: `app/services/content.py::request_publication`/`run_gates`/`process_pending_publications`, `app/api/v1/content.py`
Связанные: PUBLICATION_GATES.md, COMPLIANCE_POLICY.md, BRAND_USAGE_RULES.md, MEDIA_RIGHTS.md, DECISION_LOG D-016/D-005

## 1. Три режима публикации (ТЗ §4.11)

| Режим | ТЗ-определение | Реализация (MVP-008) |
|---|---|---|
| **Auto Publish** | разрешённые материалы и проверенные шаблоны | все гейты пройдены → статус `approved` → bot доставляет; иначе `blocked` |
| **Conditional Publish** | материалы с дополнительными условиями | медиа без подтверждённых прав допустимо, но требуется approve (`pending`); hard-нарушения → `blocked` |
| **Manual Review** | неизвестные права, финансовые заявления, спорные случаи | всегда `pending` — обзор человеком и approve/reject (`content:publish`) |

## 2. Compliance-гейты (`run_gates`)

1. **Income claims** (keyword-scan RU/EN: «гарантированный доход», guaranteed income…) → только Manual Review; auto/conditional → `blocked`. Инвариант 4 AGENTS.md (никаких неподтверждённых обещаний дохода).
2. **Attribution** (текст содержит Independent Distributor / «независим(ый|ым) дистрибьютор») → обязательна для auto/conditional; отсутствие → только Manual Review. Формулировка сопровождается логотипом — на этапе деплоя каналов (BRAND_USAGE_RULES.md).
3. **Media rights** (реестр `media_assets`) → без `confirmed` блокируется auto; conditional/manual_review — с одобрением. Инвариант 5 AGENTS.md.
4. `MWR Approval` — согласование не требуется (D-016) при обязательной приписке; каналы — Platform Identity без логотипов компаний (инвариант 3).

## 3. Delivery

- Bot-поллер доставляет `approved` (в пределах окна канала, MVP-016 — CONTENT_SCHEDULER.md) в активные Telegram-каналы (`publishing_channels.chat_id`) — статус `published` (+message_id) или `failed` (+ошибка ≤255).
- Фото (MVP-013/014): confirmed-ассеты `media_assets`, **новейшие первыми** (D-028). 1 фото → `send_photo`; 2–10 → одна `send_media_group` (caption ≤ 1024 — на первом элементе; `published_message_id` = id первого сообщения группы); >10 через upload невозможно (лимит 10 **активных** (не denied) ассетов/item — отозванный слот освобождается под замену), через реестр прав (`POST /media`) — возможно, доставка ограничена 10 новейшими. Любой отсутствующий файл → `failed` целиком (без частичной отправки и без тихого текста; retry → `approved`; восстановление — файл или PATCH → denied + retry; после отзыва auto soft-blocked → Manual Review). Отзыв прав после approve → уходит текст, если confirmed-фото не осталось (консервативно, D-028).
- **Caption-гейт** (гейт-волна MVP-013, инвариант 2/D-016): у фото-поста приписка обязана попадать в первые 1024 символа caption — иначе auto/conditional → `blocked` («attribution beyond photo caption limit»), Manual Review доступен. Окно считается от **публикуемого** заголовка (translation.title при переводе — тот же источник, что `_publication_text`); income-claims скан также покрывает заголовок перевода (фикс P1 гейт-волны MVP-014).
- Append-only попыток: blocked/rejected остаются в аудите; повтор — новая публикация (failed-доставка — retry в `approved`, гейты не перезапускаются).
- `source` доставки: сервисный principal (актор NULL).

## 4. Отложено

- Performance Feedback (статистика постов Telegram) — MVP-009 (аналитика); шаблоны проверенных постов — с Content Studio; расписание — CONTENT_SCHEDULER.md.
