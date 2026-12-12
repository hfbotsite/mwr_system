# REGISTRATION_VERIFICATION.md

> **Статус:** **Approved** (MVP-003, реализовано и покрыто тестами)
> **Источник:** ТЗ §4.9 (7 статусов, 7 действий менеджера, история не удаляется) · ТЗ §4.6 (отслеживаемые даты) · BUSINESS_REQUIREMENTS §2 · AGENTS.md инвариант 8
> **Реализация:** `backend/app/models/registration.py`, миграция `0005_registration`, `backend/app/api/v1/registrations.py`, скоупы — `backend/app/services/access.py`
> **Связанные:** CUSTOMER_FUNNEL.md, PARTNER_FUNNEL.md, ROLES_AND_PERMISSIONS.md (матрица v3), `../11_TECHNICAL_ARCHITECTURE/DATABASE_DESIGN.md` (группа Registration)

## 1. Назначение и ключевое правило

Регистрация и активное членство подтверждаются **только вручную** ответственным сотрудником в CRM (инвариант 8 AGENTS.md; `../12_SECURITY_AND_QA/ACCESS_CONTROL.md`). API не подтверждает регистрацию автоматически: каждая фиксация — отдельная запись менеджера с указанием, кто её сделал.

**Правило:** система не считает регистрацию активным клиентом до ручного подтверждения статуса (BUSINESS_REQUIREMENTS §2). Стадия `registered` воронки выставляется ответственным только на основании записей верификации (Verification Records — источник истины для маппинга, DATABASE_DESIGN §2). Начиная с D-074 стадия `active_customer` удалена из клиентской воронки: верификация `active_membership_confirmed` фиксирует факт и дату активности, но стадию воронки не меняет (какую стадию присваивать активному члену — открытый вопрос до решения владельца).

## 2. Семь статусов верификации (ТЗ §4.9)

| Код статуса | Смысл | Стадия воронки | Фиксируемая дата |
|---|---|---|---|
| `not_started` | работа с регистрацией не начата (отсутствие записей или явная запись) | до Registration Pending | — |
| `link_sent` | персональная реферальная ссылка отправлена | Registration Pending | дата отправки реферальной ссылки |
| `awaiting_confirmation` | пользователь сообщил о регистрации, подтверждение ожидается | Registration Pending | — |
| `registration_confirmed` | регистрация подтверждена менеджером вручную | Registered | дата регистрации |
| `active_membership_confirmed` | активное членство подтверждено менеджером вручную | стадию не меняет (D-074: стадия `active_customer` удалена) | дата подтверждения активности |
| `rejected` | отказ/потеря клиента с указанием причины | вне воронки | причина потери клиента (note) |
| `needs_review` | спорный случай, требует ручного разбора | вне воронки | основание проверки (note) |

Поле `referral_link` заполняется **только** вместе со статусом `link_sent`; попытка передать его с любым другим статусом — 422.

## 3. Семь действий менеджера (ТЗ §4.9) и их реализация

Каждое действие реализуется одним эндпоинтом `POST /api/v1/users/{user_id}/registration/status` (body: `status`, `note?`, `referral_link?`) и создаёт одну запись:

| Действие менеджера | Статус записи | Поля |
|---|---|---|
| Зафиксировать старт работы с регистрацией | `not_started` | `status` |
| Отправить персональную реферальную ссылку | `link_sent` | `status` + `referral_link` |
| Отметить «регистрация заявлена, подтверждение ожидается» | `awaiting_confirmation` | `status` |
| Подтвердить регистрацию | `registration_confirmed` | `status` |
| Подтвердить активное членство | `active_membership_confirmed` | `status` |
| Отклонить регистрацию с причиной | `rejected` | `status` + `note` (причина потери) |
| Отправить на ручной разбор | `needs_review` | `status` + `note` (основание) |

Автор записи (`changed_by`) фиксируется автоматически из сессии; для доверенных сервисных principals — `NULL` (решение MVP-001b). Дополнительный комментарий/основание — поле `note` (ТЗ §4.9 п.6).

## 4. Append-only: история не удаляется

- Записи верификации **не изменяются и не удаляются** через API (эндпоинтов PUT/DELETE нет — 405). Инвариант AGENTS.md; модель «Verification Records» DATABASE_DESIGN §2.
- Исправление ошибочного статуса = **новая корректирующая запись**.
- «Текущий статус» денормализованно не хранится: текущий статус = **последняя запись** по (`created_at`, `id`).
- Полная история: `GET /api/v1/users/{user_id}/registration/history` (упорядочена по времени/ id).

## 5. Кто может верифицировать (матрица RBAC v3)

Permission `registrations:verify` (верификация) — owner, team_manager, sales_manager; `registrations:read` (чтение статуса/истории) — они же + partner. Скоупы проверяются на сервере (`ensure_user_access`), скрытие элементов интерфейса механизмом доступа не является:

| Роль | Верификация (verify) | Чтение (read) | Скоуп |
|---|:-:|:-:|---|
| owner | ✔ | ✔ | все пользователи проекта |
| team_manager | ✔ | ✔ | пользователи его команд (члены + владелец команды) и пользователи, чьи лиды назначены членам его команд |
| sales_manager | ✔ | ✔ | пользователи, у которых лид назначен ему |
| partner | — (403) | ✔ | «свои пользователи»: у которых лид назначен на него |
| analyst / viewer / content_manager | — | — | нет доступа (403 по permission; для analyst чтение чужих статусов — осознанное PII-ограничение) |
| Сервисный principal (бот/workers) | ✔ | ✔ | доверенный доступ, `changed_by = NULL` |

## 6. Сводка отслеживаемых дат (ТЗ §4.6)

`GET /api/v1/users/{user_id}/registration` возвращает `{current_status, status_changed_at, dates, loss_reasons}`:

| Дата (ТЗ §4.6) | Поле ответа | Где хранится |
|---|---|---|
| Первый контакт | `dates.first_contact` | первая запись истории воронок (любая воронка), `user_funnel_stage_history.entered_at` |
| Запрос условий | `dates.terms_requested` | самая ранняя запись `membership_interested` в истории customer-воронки (`entered_at`, `min`) |
| Консультация | `dates.consultation` | самая ранняя консультация по effective date = `coalesce(consultation_date, created_at)` (по умолчанию — момент создания), при равенстве — меньший `id` (не «первая запись») |
| Отправка реферальной ссылки | `dates.referral_link_sent` | первая верификация со статусом `link_sent` |
| Регистрация | `dates.registration_confirmed` | первая верификация со статусом `registration_confirmed` |
| Подтверждение активности | `dates.activity_confirmed` | первая верификация со статусом `active_membership_confirmed` |
| Последняя проверка статуса | `dates.last_check` | `created_at` последней записи верификации |
| Причины потери клиента | `loss_reasons` | список `note` записей со статусом `rejected` (по порядку) |

При отсутствии записей верификации `current_status = "not_started"`, `status_changed_at = null`.

Наивные datetime в `consultation_date` (без таймзоны) интерпретируются как UTC (MVP-003a); tz-aware значения сохраняются как есть — PostgreSQL нормализует их при записи.

## 7. Реализация

- Модель: `app.models.registration.RegistrationVerification` (таблица `registration_verifications`; `user_id` FK RESTRICT, `changed_by` FK SET NULL, индекс `ix_reg_verif_user`).
- Миграция: `backend/alembic/versions/0005_registration.py` (портируемая: sqlite + PostgreSQL).
- Эндпоинты: `POST /users/{id}/registration/status` (201), `GET /users/{id}/registration`, `GET /users/{id}/registration/history`; access — `registrations:verify` / `registrations:read` + `ensure_user_access`.
- Тесты: `backend/tests/test_registrations.py` (полный цикл статусов, 422 referral_link, append-only/405, скоупы по ролям, сервисный principal, счётчики матрицы v3 — `test_seed_reconcile.py`).

## 8. Открытые вопросы

- **D-010 (Open):** наблюдаемые триггеры автоматической квалификации стадий — пока все переходы стадий и статусов фиксируются вручную ответственным.
- Автоматические напоминания о незавершённых верификациях (`awaiting_confirmation` без движения) — не входит в MVP-003, будущая задача.
