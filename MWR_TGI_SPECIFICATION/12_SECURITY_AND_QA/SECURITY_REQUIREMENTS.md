# SECURITY_REQUIREMENTS.md

Статус: **Approved** (MVP-001…011 — реализовано) · Источник: ТЗ §4.15, §6 · Реализация: `app/core/auth.py`, `security.py`, `access.py`, ACCESS_CONTROL.md
Связанные: ACCESS_CONTROL.md, ROLES_AND_PERMISSIONS.md, DECISION_LOG тех.п.15

## 1. Реализовано (проверено qa/security-гейтами)

| Требование | Реализация |
|---|---|
| RBAC на сервере | require_permission + row-level скоупы (access.py); инвариант 9 |
| Сессии | token_urlsafe(32) → sha256 в БД, TTL 7 дней, revoke, expires (UTC) |
| Пароли | PBKDF2-SHA256 600k + salt; verify constant-time; threadpool |
| initData Mini App | HMAC WebAppData, hex-валидация, TTL + skew guard, 503 при пустом токене |
| Service key | X-Internal-Key, fail-closed, min 32 символа в не-dev (MVP-002a) |
| Docs off в не-dev | docs/redoc/openapi отключены |
| Fail-fast | дефолтный/короткий ключ → RuntimeError на старте (MVP-002a) |
| Единые 401 | login без перечисления + dummy-верификация (MVP-002a) |
| Аудит | ai_results, append-only попытки; SET NULL акторов — тех.п.12 |
| Заголовки | CSP/HSTS prod (admin+miniapp), nosniff |
| Docker | non-root, секреты вне образа |

## 2. Отложено (DECISION_LOG тех.п.15 + ACCESS_CONTROL §8)

- Rate-limit (reverse proxy), 2FA, refresh-токены, session cap, CSP-nonce, аудит-лог операций (таблица audit_logs), pip-audit в CI, пер-сервисные ключи.
