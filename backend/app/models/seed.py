"""Reusable identity + CRM reference-data seed (roles, permissions, grants,
funnel stages).

Single source of truth used by BOTH Alembic migrations and the test suite:

* ``seed_identity_sync(bind)``  — Core-based, works on any sync
  ``Connection``/``Session``; roles + permissions + FULL reconcile of
  ``role_permissions`` against ``ROLE_PERMISSIONS`` (extra pairs deleted,
  missing pairs inserted). Used by migration 0002 (no funnel tables yet).
* ``seed_funnel_stages_sync(bind)`` — insert-if-missing funnel stages by
  (funnel_type, code); requires the funnel_stages table (migration 0004+).
* ``seed_crm_sync(bind)``       — identity + funnel stages; used by
  migration 0004.
* ``seed_identity(session)`` / ``seed_crm(session)`` — async wrappers for
  the test suite (commit at the end; the conftest fixtures use ``seed_crm``).

The seed is idempotent: running it repeatedly converges the DB to the
declared state.

RBAC matrix v3 (MVP-003, ROLES_AND_PERMISSIONS.md): 12 permissions across
7 roles. ``registrations:read`` / ``registrations:verify`` arrive with the
registration-verification module: verify is granted to owner /
team_manager / sales_manager (scoped), partner gets read-only access to
his own users. Analyst keeps ``funnel:read`` for the stage reference only —
reading a specific user's stage history is PII-scoped to owner /
team_manager / partner / sales_manager (see app.services.access).
"""

from sqlalchemy import and_, delete, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.crm import FunnelStage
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

PERMISSIONS: list[str] = [
    "roles:read",
    "users:read",
    "users:write",
    "teams:read",
    "teams:manage",
    "leads:read",
    "leads:create",
    "leads:assign",
    "funnel:read",
    "funnel:write",
    "registrations:read",
    "registrations:verify",
]

# RBAC matrix v3 (MVP-003). Scoping (which rows of a resource a role may
# touch) is enforced in the endpoints via app.services.access — this table
# only decides whether a role holds a permission at all.
ROLE_PERMISSIONS: dict[str, set[str]] = {
    "owner": {
        "roles:read",
        "users:read",
        "users:write",
        "teams:read",
        "teams:manage",
        "leads:read",
        "leads:create",
        "leads:assign",
        "funnel:read",
        "funnel:write",
        "registrations:read",
        "registrations:verify",
    },
    "team_manager": {
        "roles:read",
        "users:read",
        "teams:read",
        "teams:manage",
        "leads:read",
        "leads:create",
        "leads:assign",
        "funnel:read",
        "funnel:write",
        "registrations:read",
        "registrations:verify",
    },
    "partner": {
        "teams:read",
        "leads:read",
        "funnel:read",
        "funnel:write",
        "registrations:read",
    },
    "sales_manager": {
        "leads:read",
        "funnel:read",
        "funnel:write",
        "registrations:read",
        "registrations:verify",
    },
    "analyst": {"funnel:read", "teams:read"},
    "viewer": {"roles:read", "teams:read"},
    "content_manager": {"roles:read"},  # content:* arrive with the content module
}

# Canonical funnel stages (BUSINESS_REQUIREMENTS §2–§3; ТЗ §4.6–§4.7).
FUNNEL_STAGES: list[dict[str, object]] = [
    # Customer funnel — 10 stages (§2)
    {"funnel_type": "customer", "code": "visitor", "position": 1, "name_en": "Visitor", "name_ru": "Посетитель"},
    {"funnel_type": "customer", "code": "subscriber", "position": 2, "name_en": "Subscriber", "name_ru": "Подписчик"},
    {"funnel_type": "customer", "code": "engaged", "position": 3, "name_en": "Engaged", "name_ru": "Вовлечён"},
    {"funnel_type": "customer", "code": "travel_interested", "position": 4, "name_en": "Travel Interested", "name_ru": "Интерес к путешествиям"},
    {"funnel_type": "customer", "code": "membership_interested", "position": 5, "name_en": "Membership Interested", "name_ru": "Интерес к членству"},
    {"funnel_type": "customer", "code": "qualified_customer", "position": 6, "name_en": "Qualified Customer", "name_ru": "Квалифицированный клиент"},
    {"funnel_type": "customer", "code": "registration_pending", "position": 7, "name_en": "Registration Pending", "name_ru": "Регистрация ожидает"},
    {"funnel_type": "customer", "code": "registered", "position": 8, "name_en": "Registered", "name_ru": "Зарегистрирован"},
    {"funnel_type": "customer", "code": "active_customer", "position": 9, "name_en": "Active Customer", "name_ru": "Активный клиент"},
    {"funnel_type": "customer", "code": "retained_customer", "position": 10, "name_en": "Retained Customer", "name_ru": "Удержанный клиент"},
    # Partner funnel — 9 stages (§3)
    {"funnel_type": "partner", "code": "income_interested", "position": 1, "name_en": "Income Interested", "name_ru": "Интерес к доходу"},
    {"funnel_type": "partner", "code": "business_interested", "position": 2, "name_en": "Business Interested", "name_ru": "Интерес к бизнесу"},
    {"funnel_type": "partner", "code": "qualified_partner_lead", "position": 3, "name_en": "Qualified Partner Lead", "name_ru": "Квалифицированный лид-партнёр"},
    {"funnel_type": "partner", "code": "consultation_requested", "position": 4, "name_en": "Consultation Requested", "name_ru": "Запрос консультации"},
    {"funnel_type": "partner", "code": "business_presentation", "position": 5, "name_en": "Business Presentation", "name_ru": "Бизнес-презентация"},
    {"funnel_type": "partner", "code": "registration_pending", "position": 6, "name_en": "Registration Pending", "name_ru": "Регистрация ожидает"},
    {"funnel_type": "partner", "code": "registered_partner", "position": 7, "name_en": "Registered Partner", "name_ru": "Зарегистрированный партнёр"},
    {"funnel_type": "partner", "code": "partner_onboarding", "position": 8, "name_en": "Partner Onboarding", "name_ru": "Онбординг партнёра"},
    {"funnel_type": "partner", "code": "active_partner", "position": 9, "name_en": "Active Partner", "name_ru": "Активный партнёр"},
]


def seed_funnel_stages_sync(bind) -> None:
    """Insert-if-missing funnel stages by (funnel_type, code). No commit."""
    existing = {
        (funnel_type, code)
        for funnel_type, code in bind.execute(
            select(FunnelStage.funnel_type, FunnelStage.code)
        )
    }
    missing = [
        dict(stage) for stage in FUNNEL_STAGES
        if (stage["funnel_type"], stage["code"]) not in existing
    ]
    if missing:
        bind.execute(insert(FunnelStage), missing)


def seed_identity_sync(bind) -> None:
    """Reconcile roles/permissions/grants (no funnel stages).

    Caller owns the transaction. ``bind`` may be a ``Connection`` (Alembic
    migrations) or a sync ``Session``; only Core-level ``execute`` calls
    are used. Used directly by migration 0002, where the funnel_stages
    table does not exist yet.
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


def seed_crm_sync(bind) -> None:
    """Full CRM seed: identity data + funnel stage reference (MVP-002+).

    Used by migration 0004 and the test suite (the funnel_stages table must
    exist).
    """
    seed_identity_sync(bind)
    seed_funnel_stages_sync(bind)


async def seed_identity(session: AsyncSession) -> None:
    """Async identity-only variant (roles/permissions/matrix; commits)."""

    def _run(sync_session) -> None:
        seed_identity_sync(sync_session)

    await session.run_sync(_run)
    await session.commit()


async def seed_crm(session: AsyncSession) -> None:
    """Async full CRM variant for the test suite (commits when done)."""

    def _run(sync_session) -> None:
        seed_crm_sync(sync_session)

    await session.run_sync(_run)
    await session.commit()
