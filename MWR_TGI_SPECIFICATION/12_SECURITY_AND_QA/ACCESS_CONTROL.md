# ACCESS_CONTROL.md — контроль доступа платформы TGI

> **Статус:** Approved (MVP-001b, 2026-11-23).
> **Содержание (по ТЗ):** серверная авторизация, защищённые сессии, контроль API (ТЗ §4.8, §6).
> **Реализация:** `backend/app/core/security.py`, `backend/app/core/auth.py`, `backend/app/api/v1/auth.py`, миграция `0003_auth_and_matrix`.

## 1. Принципалы и схема аутентификации

| Принципал | Кто это | Способ аутентификации | Права |
|---|---|---|---|
| **Service principal** | Бот (aiogram), фоновые задачи (Celery), прочие внутренние сервисы | Заголовок `X-Internal-Key: <shared key>` (сравнение `compare_digest`, fail-closed при пустом ключе) | Полный доступ ко всем permission'ам — **осознанное решение MVP-001b** (см. §7) |
| **User principal** (человек) | Web Admin (сейчас), Telegram Mini App (позже, MVP-006) | `POST /api/v1/auth/login` {email, password} → `{access_token, expires_at}`; далее `Authorization: Bearer <token>` | По RBAC-матрице ролей пользователя (§3) |
| **Telegram initData** | Mini App | Верификация initData на сервере | **Planned — задача Mini App (MVP-006)**, в MVP-001b не реализована |

Правила логина:

- email нормализуется (trim + lowercase) и при создании, и при логине → поиск детерминированный.
- Единый ответ `401 Invalid email or password` для «нет такого email» и «неверный пароль» (без перечисления аккаунтов).
- Пользователь без пароля (бот-пользователи) и неактивный аккаунт → тот же единый `401 Invalid email or password` (отдельного ответа «no password set» больше нет); при неизвестном email выполняется dummy-верификация PBKDF2 против захардкоженного хеша — защита от timing-перечисления аккаунтов.
- Мини-приложение: серверная верификация Telegram initData будет добавлена в MVP-006; до тех пор Mini App в схеме не участвует.

## 2. Модель сессий

Таблица `sessions` (миграция `0003`):

- Сырой токен генерируется `secrets.token_urlsafe(32)`, **возвращается клиенту один раз при логине и никогда не хранится**. В БД хранится только `token_hash` = SHA-256-хекс токена (уникальный индекс).
- TTL по умолчанию **7 дней** (`Settings.session_ttl_days = 7`, переменная `SESSION_TTL_DAYS`).
- `revoked_at` — logout помечает сессию отозванной (append-only стиль: запись не удаляется).
- Проверка валидности: сессия существует, `revoked_at IS NULL`, `expires_at > now()`, пользователь активен — иначе `401`.
- `user_agent` — сохраняется для аудита (обрезается до 255 символов).
- Таблица: `id` (PK, Integer/BigInteger-variant), `user_id` (FK → users, RESTRICT, индекс `ix_sessions_user`), `token_hash` (String(64), UNIQUE), `created_at`, `expires_at`, `revoked_at` (nullable), `user_agent` (nullable).

Эндпоинты:

- `POST /api/v1/auth/login` — публичный.
- `POST /api/v1/auth/logout` — Bearer-токен; устанавливает `revoked_at`; после этого токен отклоняется всеми эндпоинтами.
- `GET /api/v1/auth/me` — Bearer-токен; `{id, email, display_name, roles, permissions}`.

## 3. RBAC-матрица (MVP-001b, seed)

Разрешения (`permissions`): `roles:read`, `users:read`, `users:write`.

| Роль | Права в MVP-001b |
|---|---|
| **owner** | все три (`roles:read`, `users:read`, `users:write`) |
| **team_manager** | `users:read`, `roles:read` |
| partner, sales_manager, content_manager, analyst, viewer | без CRM-прав (403 на защищённые ручки) |

- **Полная матрица «роль × раздел × операция» — MVP-002**, источник: `05_CRM_AND_TEAM/ROLES_AND_PERMISSIONS.md`.
- Seed работает как **reconcile**: матрица `role_permissions` пересчитывается к целевому состоянию (лишние пары удаляются, недостающие вставляются); роли/permissions — insert-if-missing. Вызывается миграцией `0003` и тестами.
- Роли в RU-локали: owner = «Владелец», team_manager = «Руководитель команды», partner = «Партнёр», sales_manager = «Руководитель продаж», content_manager = «Контент-менеджер», analyst = «Аналитик», viewer = «Наблюдатель».
- Запланировано: `content_manager` → `content:*` (появятся с контент-модулем).

## 4. Enforcement (серверная проверка)

- Общий роутер `/api/v1` **не вешает авторизацию «на всё»**: каждый эндпоинт защищён явно.
- `get_principal` (зависимость FastAPI): `Authorization: Bearer` → валидная сессия → User principal; иначе валидный `X-Internal-Key` → service principal; иначе `401`. Некорректный Bearer **не** «проваливается» в проверку сервисного ключа.
- `require_permission(code)` — dependency-factory: service principal проходит всегда (полный доступ), user — по матрице `role_permissions`; иначе `403 {"detail": "Permission required: <code>"}`.
- Проверка прав выполняется **на серверной стороне** (инвариант AGENTS п.9): скрытие элементов интерфейса не является контролем доступа.
- Текущее покрытие: `GET /api/v1/roles` и `GET /api/v1/permissions` → `roles:read`; `POST /api/v1/roles`, `PATCH|DELETE /api/v1/roles/{code}` → `roles:assign` (D-032: роль `owner` защищена — не удаляется и не теряет имеющихся прав, 409); `POST /api/v1/users` → `users:write`; `PATCH /api/v1/users/{id}/status` → `users:write` (D-030: не-active аккаунт не входит, сессия прекращается — `auth/login`, `POST /miniapp/auth` и разрешение принципала); `GET /api/v1/users/{id}` → `users:read`; `/auth/login` — публичный; `/auth/logout`, `/auth/me` — Bearer. `/health` — публичный.

## 5. Пароли

- Хеш: **PBKDF2-SHA256, 600 000 итераций** (OWASP 2024; поднято с 100k временного значения MVP-001). Формат: `pbkdf2_sha256$<iterations>$<salt-hex>$<digest-hex>`, соль 16 байт, сравнение `compare_digest`.
- Минимальная длина пароля: **8** (`UserCreate.password`, pydantic `min_length=8`, максимум 128). Тестируется.
- Пароль никогда не логируется и не возвращается API.

## 6. Fail-fast и docs-off (`app/main.py`, фабрика `create_app`)

При `app_env != "dev"` на старте (создание приложения — импорт модуля, uvicorn не поднимется):

1. `internal_api_key` пустой **или** равен дефолту `change-me-internal-key` → `RuntimeError` (нельзя эксплуатировать не-dev с предсказуемым сервисным ключом).
2. Интерактивная документация отключена: `docs_url=None, redoc_url=None, openapi_url=None`.

В `dev` — Swagger/ReDoc/OpenAPI доступны, дефолтный ключ допустим (локальная разработка).

## 7. Осознанные ограничения (MVP-001b)

- **Service principal = полный доступ.** Общий ключ доверенных сервисов минует RBAC. Риск принимается: сервисы работают внутри compose-сети, ключ не публикуется; при появлении внешних интеграторов — отдельные principals сscoped-правами (TODO после MVP).
- Один общий сервисный ключ на все сервисы (без per-service ключей) — MVP-масштаб.
- Нет refresh-токенов: по истечении 7 дней повторный логин. Refresh — вне скоупа MVP-001b.
- Нет 2FA, нет rate-limit на login (TODO после MVP), нет re-hash-on-login при изменении числа итераций.

## 8. Будущие расширения (не входят в MVP-001b)

- Telegram Mini App: серверная верификация `initData` (HMAC) — **MVP-006**.
- Refresh-токены / ротация сессий.
- 2FA для Web Admin.
- Rate limiting и блокировка по brute-force.
- Per-service ключи/credentials для внутренних сервисов.

## 9. Проверка соблюдения (QA)

- Тесты: `backend/tests/test_auth.py` (login/logout/me, expiry, revoke, 403), `test_main_app.py` (fail-fast, docs-off), `test_seed_reconcile.py`, `test_identity_service.py` (create_owner, схемы, min_length), `test_api_roles_users.py`, `test_migrations.py` (цепочка 0001–0003 на SQLite).
- Контейнерный прогон против PostgreSQL: `docker compose run --rm api-test`.
- CLI bootstrap: `python -m app.cli create-owner --email ... --password ...` (сервис-функция `app.services.identity.create_owner`; повторный email → ошибка 409-типа).
