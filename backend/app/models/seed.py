"""Reusable identity reference-data seed (roles, permissions, grants).

Single source of truth used by BOTH Alembic migrations and the test suite:

* ``seed_identity_sync(bind)``  — Core-based, works on any sync
  ``Connection``/``Session``; used by the migrations (no commit — Alembic
  owns the transaction). Since MVP-001b it performs a FULL reconcile of
  ``role_permissions`` against ``ROLE_PERMISSIONS``: extra pairs are deleted,
  missing pairs are inserted; roles/permissions themselves stay
  insert-if-missing.
* ``seed_identity(session)``    — async wrapper used by tests
  (commits at the end).

The seed is idempotent: running it repeatedly converges the DB to the
declared state.
"""

from sqlalchemy import and_, delete, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.identity import Permission, Role, role_permissions

ROLES: list[dict[str, str]] = [
    {"code": "owner", "name_en": "Owner", "name_ru": "Владелец"},
    {"code": "team_manager", "name_en": "Team Manager", "name_ru": "Руководитель команды"},
    {"code": "partner", "name_en": "Partner", "name_ru": "Партнёр"},
    {
        "code": "sales_manager",
        "name_en": "Sales Manager",
        "name_ru": "Руководитель продаж",
    },
    {
        "code": "content_manager",
        "name_en": "Content Manager",
        "name_ru": "Контент-менеджер",
    },
    {"code": "analyst", "name_en": "Analyst", "name_ru": "Аналитик"},
    {"code": "viewer", "name_en": "Viewer", "name_ru": "Наблюдатель"},
]

PERMISSIONS: list[str] = ["roles:read", "users:read", "users:write"]

# MVP-001b seed matrix: owner -> all, team_manager -> read-only grants.
# Full RBAC matrix arrives with MVP-002 (ROLES_AND_PERMISSIONS.md); partner,
# sales_manager, content_manager, analyst, viewer stay without CRM grants.
ROLE_PERMISSIONS: dict[str, set[str]] = {
    "owner": {"roles:read", "users:read", "users:write"},
    "team_manager": {"users:read", "roles:read"},
}


def seed_identity_sync(bind) -> None:
    """Reconcile roles/permissions/grants. Caller owns the transaction.

    ``bind`` may be a ``Connection`` (Alembic migrations) or a sync
    ``Session``; only Core-level ``execute`` calls are used.
    """
    # --- roles (insert-if-missing) ---
    existing_roles = {code for (code,) in bind.execute(select(Role.code))}
    missing_roles = [dict(item) for item in ROLES if item["code"] not in existing_roles]
    if missing_roles:
        bind.execute(
            insert(Role),
            [dict(item, is_system=True) for item in missing_roles],
        )

    # --- permissions (insert-if-missing) ---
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

    # --- role_permissions: full reconcile to the declared matrix ---
    desired_pairs: set[tuple[int, int]] = set()
    for role_code, perm_codes in ROLE_PERMISSIONS.items():
        role_id = role_ids.get(role_code)
        if role_id is None:
            continue
        for perm_code in perm_codes:
            permission_id = permission_ids.get(perm_code)
            if permission_id is None:
                continue
            desired_pairs.add((role_id, permission_id))

    existing_pairs: set[tuple[int, int]] = set(
        bind.execute(
            select(role_permissions.c.role_id, role_permissions.c.permission_id)
        )
    )

    stale_pairs = existing_pairs - desired_pairs
    if stale_pairs:
        # Portable tuple delete: OR of ANDed key equality (sqlite + PG).
        conditions = [
            and_(
                role_permissions.c.role_id == role_id,
                role_permissions.c.permission_id == permission_id,
            )
            for role_id, permission_id in stale_pairs
        ]
        bind.execute(delete(role_permissions).where(or_(*conditions)))

    missing_pairs = [
        {"role_id": role_id, "permission_id": permission_id}
        for role_id, permission_id in sorted(desired_pairs - existing_pairs)
    ]
    if missing_pairs:
        bind.execute(insert(role_permissions), missing_pairs)


async def seed_identity(session: AsyncSession) -> None:
    """Async variant for the test suite (commits when done)."""

    def _run(sync_session) -> None:
        seed_identity_sync(sync_session)

    await session.run_sync(_run)
    await session.commit()
