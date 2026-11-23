"""Reusable identity reference-data seed (roles, permissions, grants).

Single source of truth used by BOTH Alembic migration 0002 and the test
suite:

* ``seed_identity_sync(bind)``  — Core-based, works on any sync
  ``Connection``/``Session``; used by the migration (no commit — Alembic
  owns the transaction).
* ``seed_identity(session)``    — async wrapper used by tests
  (commits at the end).

The seed is idempotent: rows are inserted only when missing.
"""

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.identity import Permission, Role, role_permissions

ROLES: list[dict[str, str]] = [
    {"code": "owner", "name_en": "Owner", "name_ru": "Владелец"},
    {"code": "team_manager", "name_en": "Team Manager", "name_ru": "Team Manager"},
    {"code": "partner", "name_en": "Partner", "name_ru": "Партнёр"},
    {"code": "sales_manager", "name_en": "Sales Manager", "name_ru": "Sales Manager"},
    {
        "code": "content_manager",
        "name_en": "Content Manager",
        "name_ru": "Content Manager",
    },
    {"code": "analyst", "name_en": "Analyst", "name_ru": "Аналитик"},
    {"code": "viewer", "name_en": "Viewer", "name_ru": "Наблюдатель"},
]

PERMISSIONS: list[str] = ["roles:read", "users:read", "users:write"]

# Seed matrix only: owner -> all, team_manager -> read-only grants.
# Full RBAC matrix is a separate task (see ROLES_AND_PERMISSIONS.md).
ROLE_PERMISSIONS: dict[str, set[str]] = {
    "owner": {"roles:read", "users:read", "users:write"},
    "team_manager": {"users:read", "roles:read"},
}


def seed_identity_sync(bind) -> None:
    """Insert missing roles/permissions/grants. Caller owns the transaction.

    ``bind`` may be a ``Connection`` (Alembic migrations) or a sync
    ``Session``; only Core-level ``execute`` calls are used.
    """
    # --- roles ---
    existing_roles = {code for (code,) in bind.execute(select(Role.code))}
    missing_roles = [dict(item) for item in ROLES if item["code"] not in existing_roles]
    if missing_roles:
        bind.execute(
            insert(Role),
            [dict(item, is_system=True) for item in missing_roles],
        )

    # --- permissions ---
    existing_permissions = {code for (code,) in bind.execute(select(Permission.code))}
    missing_permissions = [
        {"code": code} for code in PERMISSIONS if code not in existing_permissions
    ]
    if missing_permissions:
        bind.execute(insert(Permission), missing_permissions)

    # --- resolve ids (covers both freshly inserted and pre-existing rows) ---
    role_ids: dict[str, int] = {}
    for row in bind.execute(select(Role.id, Role.code)):
        role_ids[row.code] = row.id
    permission_ids: dict[str, int] = {}
    for row in bind.execute(select(Permission.id, Permission.code)):
        permission_ids[row.code] = row.id

    # --- role_permissions (skip pairs that already exist) ---
    desired_pairs: list[dict[str, int]] = []
    for role_code, perm_codes in ROLE_PERMISSIONS.items():
        role_id = role_ids.get(role_code)
        if role_id is None:
            continue
        for perm_code in perm_codes:
            permission_id = permission_ids.get(perm_code)
            if permission_id is None:
                continue
            desired_pairs.append({"role_id": role_id, "permission_id": permission_id})

    existing_pairs: set[tuple[int, int]] = set(
        bind.execute(
            select(role_permissions.c.role_id, role_permissions.c.permission_id)
        )
    )
    missing_pairs = [
        pair
        for pair in desired_pairs
        if (pair["role_id"], pair["permission_id"]) not in existing_pairs
    ]
    if missing_pairs:
        bind.execute(insert(role_permissions), missing_pairs)


async def seed_identity(session: AsyncSession) -> None:
    """Async variant for the test suite (commits when done)."""

    def _run(sync_session) -> None:
        seed_identity_sync(sync_session)

    await session.run_sync(_run)
    await session.commit()
